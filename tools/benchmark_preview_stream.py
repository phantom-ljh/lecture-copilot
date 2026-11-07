"""Operator-only real TCP preview timing; no paid service or model acquisition."""

import argparse
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx

from lecture_copilot.capture.preview import PreviewResult
from lecture_copilot.capture.word_agreement import WordAgreementTracker
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.translation.models import text_hash


def failure_fields(error, end):
    fields = {'status': 'failed', 'error_type': type(error).__name__,
              'failed_window_end_seconds': end}
    if isinstance(error, httpx.HTTPStatusError):
        fields['http_status'] = error.response.status_code
    return fields


def inspect_frames(parts, content, start, session, tracker, previous, agreement_enabled):
    """Check source and agreement; emit counts/hashes without saving spoken text."""
    if [part['event'] for _, part in parts] != ['transcript', 'completed']:
        raise ValueError('invalid preview stage sequence')
    first, final = [PreviewResult.model_validate(part['value']) for _, part in parts]
    raw = final.transcription
    if (first.transcription != raw or first.agreement != final.agreement
            or first.cpu_threads != final.cpu_threads
            or first.beam_size != final.beam_size
            or first.decoding_policy != final.decoding_policy
            or first.transcription_reused != final.transcription_reused
            or raw.source.sha256 != hashlib.sha256(content).hexdigest()
            or raw.source.size_bytes != len(content)
            or final.start_sample != start
            or first.start_sample != start
            or final.sample_count != (len(content) - 44) // 2
            or first.sample_count != final.sample_count
            or final.translation_status not in ('completed', 'empty')
            or first.translation_status != 'not_requested'):
        raise ValueError('preview stage source mismatch')
    metrics = {'word_agreement_enabled': agreement_enabled,
               'asr_model_name': raw.model_name, 'asr_weights_sha256': raw.model_sha256,
               'translated_text_sha256': (text_hash(final.translation.translated_text)
                                           if final.translation else None),
               'transcription_reused': final.transcription_reused,
               'decoding_policy': final.decoding_policy, 'beam_size': final.beam_size,
               'cpu_threads': final.cpu_threads,
               'asr_result_inference_seconds': raw.inference_seconds,
               'native_asr_work_seconds': None if final.transcription_reused else raw.inference_seconds,
               'native_first_pass_seconds': (raw.decode_timing.first_pass_seconds
                   if raw.decode_timing and not final.transcription_reused else None),
               'native_first_pass_word_alignment': raw.decode_timing.first_pass_word_alignment if raw.decode_timing else None,
               'native_text_token_decode': raw.decode_timing.text_token_decode if raw.decode_timing else None,
               'native_alignment_retry_seconds': (raw.decode_timing.alignment_retry_seconds
                   if raw.decode_timing and not final.transcription_reused else None),
               'translation_result_inference_seconds': final.translation.inference_seconds if final.translation else None}
    if agreement_enabled:
        if raw.words is None or final.agreement is None:
            raise ValueError('aligned preview evidence unavailable')
        a = final.agreement
        # Null evidence means the server conservatively discarded its previous state.
        if a.previous_source_sha256 is None:
            tracker.clear()
        expected = tracker.observe(raw, start, session,
            previous.source.sha256 if previous else None,
            text_hash(previous.raw_text) if previous else None)
        if a != expected:
            raise ValueError('preview agreement evidence mismatch')
        metrics.update(aligned_word_count=len(raw.words),
            matched_word_count=a.matched_word_count,
            pending_word_count=len(raw.words) - a.matched_word_count,
            hypothesis_text_changed=(previous.raw_text != raw.raw_text) if previous else None,
            agreement_source_binding_valid=True)
    return raw, metrics



def read_excerpt(path, offset_seconds):
    if type(offset_seconds) is not int or not 0 <= offset_seconds <= 3588:
        raise ValueError("bounded audio offset required")
    with open_audio(path) as audio:
        if audio.getnframes() < (offset_seconds + 12) * 16000:
            raise ValueError("requested twelve-second excerpt unavailable")
        audio.setpos(offset_seconds * 16000)
        pcm = audio.readframes(12 * 16000)
        if len(pcm) != 12 * 32000:
            raise ValueError("truncated audio excerpt")
        return pcm


def main():
    parser = argparse.ArgumentParser(
        description="Bounded loopback preview stages; no downloads or TLS."
    )
    for name in ("audio", "asr-model", "translation-model", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--model-versions-reference")
    parser.add_argument('--preview-asr-model', type=Path)
    parser.add_argument("--word-agreement", action="store_true",
                        help="Enable and independently verify native aligned preview agreement")
    parser.add_argument("--temperature-zero", action="store_true",
                        help="Disable native temperature fallback for preview only")
    parser.add_argument("--beam-size", type=int, choices=(3, 5), default=5)
    parser.add_argument("--cpu-threads", type=int, choices=(2, 4), default=2)
    parser.add_argument("--offset-seconds", type=int, default=0)
    parser.add_argument("--alignment-first", action="store_true")
    parser.add_argument('--text-decode', action='store_true',
                        help='Opt into native short-English text-token decoding')
    parser.add_argument('--startup-warmup', action='store_true',
                        help='Preload preview ASR/MT before readiness; record startup separately')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("new output required")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", args.source_id):
        raise ValueError("bounded source identifier required")
    pcm = read_excerpt(args.audio, args.offset_seconds)
    preview_model = args.preview_asr_model or args.asr_model
    with (preview_model/'model.bin').open('rb') as stream:
        expected_weights = hashlib.file_digest(stream, 'sha256').hexdigest()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    root = Path(__file__).resolve().parents[1]
    # Port selection is bounded; a bind race fails startup rather than retrying forever.
    report = {
        "schema_version": "1",
        "status": "incomplete",
        "scope": "native_staged_preview_loopback_tcp",
        "source_id": args.source_id,
        "formal_asr_model": args.asr_model.name,
        "preview_asr_model": (args.preview_asr_model or args.asr_model).name,
        "preview_weights_sha256": expected_weights,
        "items": [],
        "transport": "HTTP loopback TCP with uvicorn; no TLS, authentication or browser",
        "actual_browser_latency_measured": False,
        "accuracy_improvement_verified": False,
        "one_hour_endurance_verified": False,
        "model_versions_reference": args.model_versions_reference,
        "platform": platform.platform(),
        "asr_compute": f"CPU int8, threads={args.cpu_threads}, beam_size={args.beam_size}",
        "word_agreement_enabled": args.word_agreement,
        "text_token_decode_enabled": args.text_decode,
        "startup_warmup_enabled": args.startup_warmup,
        "beam_size": args.beam_size,
        "cpu_threads": args.cpu_threads,
        "alignment_first_9s_enabled": args.alignment_first,
        "alignment_scope": ("all_windows_native_words" if args.word_agreement else
                            "coarse_text_spans" if args.text_decode else
                            "rolling_9s_only" if args.alignment_first else "native_fallback"),
        "audio_offset_seconds": args.offset_seconds,
        "decoding_policy": "temperature_zero" if args.temperature_zero else "native_fallback",
    }
    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        env = dict(
            os.environ,
            LECTURE_COPILOT_ENABLE_LIVE_PREVIEW="true",
            LECTURE_COPILOT_PREVIEW_BEAM_SIZE=str(args.beam_size),
            LECTURE_COPILOT_PREVIEW_CPU_THREADS=str(args.cpu_threads),
            LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST=str(args.alignment_first).lower(),
            LECTURE_COPILOT_ENABLE_PREVIEW_TEMPERATURE_ZERO=str(args.temperature_zero).lower(),
            LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE=str(args.text_decode).lower(),
            LECTURE_COPILOT_ENABLE_PREVIEW_STARTUP_WARMUP=str(args.startup_warmup).lower(),
            LECTURE_COPILOT_ENABLE_PREVIEW_WORD_AGREEMENT=str(args.word_agreement).lower(),
            LECTURE_COPILOT_ASR_MODEL_PATH=str(args.asr_model.resolve()),
            LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH=str((args.preview_asr_model or args.asr_model).resolve()),
            LECTURE_COPILOT_TRANSLATION_MODEL_PATH=str(args.translation_model.resolve()),
            LECTURE_COPILOT_SESSION_DATABASE_PATH=str(data / "sessions.sqlite3"),
            LECTURE_COPILOT_COURSE_DATABASE_PATH=str(data / "courses.sqlite3"),
        )
        env.pop("LECTURE_COPILOT_NETWORK_ORIGIN", None)
        env.pop("LECTURE_COPILOT_NETWORK_ACCESS_TOKEN", None)
        with (data / "server.log").open("w") as log:
            startup_started = time.monotonic()
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "lecture_copilot.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                env=env,
                cwd=root,
                stdout=log,
                stderr=log,
            )
            attempted_end = None
            try:
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}", timeout=35, trust_env=False
                ) as client:
                    deadline = time.monotonic() + (45 if args.startup_warmup else 10)
                    while True:
                        if server.poll() is not None:
                            raise RuntimeError("server startup failed")
                        try:
                            if client.get("/api/v1/health").status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        if time.monotonic() > deadline:
                            raise RuntimeError("startup budget exceeded")
                        time.sleep(0.05)
                    report['startup_ready_seconds'] = time.monotonic() - startup_started
                    session = str(uuid4())
                    tracker = WordAgreementTracker()
                    previous = None
                    for i, end in enumerate((3, 6, 9, 12, 12)):
                        attempted_end = end
                        count = min(end, 9)
                        start = end - count
                        content = wav_chunk(pcm[start * 32000 : end * 32000])
                        at = time.monotonic()
                        parts = []
                        params = {'stream': 'true', 'translate': 'true',
                                  'start_sample': start * 16000}
                        if args.word_agreement:
                            params.update(preview_session=session,
                                          window_sha256=hashlib.sha256(content).hexdigest())
                            if previous is not None:
                                params.update(previous_source_sha256=previous.source.sha256,
                                              previous_text_sha256=text_hash(previous.raw_text))
                        with client.stream(
                            "POST",
                            "/api/v1/audio/preview",
                            params=params,
                            content=content,
                            headers={"Content-Type": "audio/wav"},
                        ) as response:
                            response.raise_for_status()
                            for line in response.iter_lines():
                                parts.append((time.monotonic() - at, json.loads(line)))
                        raw, metrics = inspect_frames(parts, content, start * 16000, session,
                                                      tracker, previous, args.word_agreement)
                        if (metrics["decoding_policy"] != report["decoding_policy"]
                                or metrics["beam_size"] != args.beam_size
                                or metrics['native_text_token_decode'] != args.text_decode
                                or metrics["cpu_threads"] != args.cpu_threads):
                            raise ValueError("configured preview decoding policy mismatch")
                        if raw.model_sha256 != expected_weights or raw.model_name != preview_model.name:
                            raise ValueError('configured preview model mismatch')
                        expected_alignment = args.word_agreement or (
                            not args.text_decode and args.alignment_first and count == 9 and start > 0)
                        if (raw.decode_timing is None
                                or raw.decode_timing.first_pass_word_alignment != expected_alignment):
                            raise ValueError("native alignment profile mismatch")
                        previous = raw
                        item = {
                            "end_seconds": end,
                            "audio_end_seconds": args.offset_seconds + end,
                            "window_seconds": count,
                            "cold": i == 0 and not args.startup_warmup,
                            "first_request": i == 0,
                            "identical_previous_window": i == 4,
                            "english_first_frame_seconds": parts[0][0],
                            "bilingual_completed_seconds": parts[1][0],
                            "english_wait_avoided_seconds": parts[1][0] - parts[0][0],
                            "english_post_native_seconds": (parts[0][0] - raw.inference_seconds
                                if not metrics["transcription_reused"] else None),
                            "input_sha256": hashlib.sha256(content).hexdigest(),
                            "transcript_sha256": hashlib.sha256(
                                raw.raw_text.encode()
                            ).hexdigest(),
                            "source_binding_valid": True,
                            **metrics,
                        }
                        report["items"].append(item)
                        print(
                            json.dumps(
                                {
                                    k: item[k]
                                    for k in (
                                        "end_seconds",
                                        "english_first_frame_seconds",
                                        "bilingual_completed_seconds",
                                    )
                                }
                            ),
                            flush=True,
                        )
                    report["preview_archive_writes"] = 0
                    assert not (data / "sessions.sqlite3").exists()
                    report['status'] = 'completed'
            except Exception as error:  # noqa: BLE001 - record native/transport failures and reap workers.
                report.update(failure_fields(error, attempted_end))
            finally:
                server.terminate()
                try:
                    server.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
        report["cleanup_completed"] = True
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    return int(report['status'] != 'completed')


if __name__ == "__main__":
    raise SystemExit(main())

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


def inspect_frames(parts, content, start, session, tracker, previous, agreement_enabled):
    """Check source and agreement; emit counts/hashes without saving spoken text."""
    if [part['event'] for _, part in parts] != ['transcript', 'completed']:
        raise ValueError('invalid preview stage sequence')
    first, final = [PreviewResult.model_validate(part['value']) for _, part in parts]
    raw = final.transcription
    if (first.transcription != raw or first.agreement != final.agreement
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
               'transcription_reused': final.transcription_reused,
               'decoding_policy': final.decoding_policy, 'beam_size': final.beam_size}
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


def main():
    parser = argparse.ArgumentParser(
        description="Bounded loopback preview stages; no downloads or TLS."
    )
    for name in ("audio", "asr-model", "translation-model", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--model-versions-reference")
    parser.add_argument("--word-agreement", action="store_true",
                        help="Enable and independently verify native aligned preview agreement")
    parser.add_argument("--temperature-zero", action="store_true",
                        help="Disable native temperature fallback for preview only")
    parser.add_argument("--beam-size", type=int, choices=(3, 5), default=5)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("new output required")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", args.source_id):
        raise ValueError("bounded source identifier required")
    with open_audio(args.audio) as audio:
        if audio.getnframes() < 12 * 16000:
            raise ValueError("at least twelve seconds of canonical WAV required")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    root = Path(__file__).resolve().parents[1]
    # Port selection is bounded; a bind race fails startup rather than retrying forever.
    with open_audio(args.audio) as audio:
        pcm = audio.readframes(12 * 16000)
    report = {
        "schema_version": "1",
        "scope": "native_staged_preview_loopback_tcp",
        "source_id": args.source_id,
        "items": [],
        "transport": "HTTP loopback TCP with uvicorn; no TLS, authentication or browser",
        "actual_browser_latency_measured": False,
        "accuracy_improvement_verified": False,
        "one_hour_endurance_verified": False,
        "model_versions_reference": args.model_versions_reference,
        "platform": platform.platform(),
        "asr_compute": f"CPU int8, two threads, beam_size={args.beam_size}",
        "word_agreement_enabled": args.word_agreement,
        "beam_size": args.beam_size,
        "decoding_policy": "temperature_zero" if args.temperature_zero else "native_fallback",
    }
    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        env = dict(
            os.environ,
            LECTURE_COPILOT_ENABLE_LIVE_PREVIEW="true",
            LECTURE_COPILOT_PREVIEW_BEAM_SIZE=str(args.beam_size),
            LECTURE_COPILOT_ENABLE_PREVIEW_TEMPERATURE_ZERO=str(args.temperature_zero).lower(),
            LECTURE_COPILOT_ENABLE_PREVIEW_WORD_AGREEMENT=str(args.word_agreement).lower(),
            LECTURE_COPILOT_ASR_MODEL_PATH=str(args.asr_model.resolve()),
            LECTURE_COPILOT_TRANSLATION_MODEL_PATH=str(args.translation_model.resolve()),
            LECTURE_COPILOT_SESSION_DATABASE_PATH=str(data / "sessions.sqlite3"),
            LECTURE_COPILOT_COURSE_DATABASE_PATH=str(data / "courses.sqlite3"),
        )
        env.pop("LECTURE_COPILOT_NETWORK_ORIGIN", None)
        env.pop("LECTURE_COPILOT_NETWORK_ACCESS_TOKEN", None)
        with (data / "server.log").open("w") as log:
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
            try:
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}", timeout=35, trust_env=False
                ) as client:
                    deadline = time.monotonic() + 10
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
                    session = str(uuid4())
                    tracker = WordAgreementTracker()
                    previous = None
                    for i, end in enumerate((3, 6, 9, 12, 12)):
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
                                or metrics["beam_size"] != args.beam_size):
                            raise ValueError("configured preview decoding policy mismatch")
                        previous = raw
                        item = {
                            "end_seconds": end,
                            "window_seconds": count,
                            "cold": i == 0,
                            "identical_previous_window": i == 4,
                            "english_first_frame_seconds": parts[0][0],
                            "bilingual_completed_seconds": parts[1][0],
                            "english_wait_avoided_seconds": parts[1][0] - parts[0][0],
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


if __name__ == "__main__":
    main()

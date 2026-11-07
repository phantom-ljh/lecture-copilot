"""Bounded, wall-clock paced native capture + preview HTTP replay (operator only)."""

import argparse
import hashlib
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from uuid import uuid4

import httpx

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.capture.models import CaptureDetail
from lecture_copilot.capture.preview import PreviewResult
from lecture_copilot.capture.progress import CaptionProgress
from lecture_copilot.capture.transcripts import ChunkTranscript
from lecture_copilot.capture.translations import ChunkTranslation
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.classroom_caption_reference import load
from lecture_copilot.translation.models import text_hash
from tools.analyze_live_cadence import analyze as analyze_cadence
from tools.benchmark_preview_stream import failure_fields, inspect_frames


def digest(data):
    return hashlib.sha256(data).hexdigest()


def distribution(values):
    """Nearest-rank percentiles; explicit empty samples, no invented zero latency."""
    ordered = sorted(values)
    if not ordered:
        return {'count': 0, 'mean': None, 'p50': None, 'p95': None, 'max': None}
    return {'count': len(ordered), 'mean': sum(ordered) / len(ordered),
            'p50': ordered[math.ceil(len(ordered) * .5) - 1],
            'p95': ordered[math.ceil(len(ordered) * .95) - 1], 'max': ordered[-1]}


def validate_replay_window(offset, duration):
    if (type(offset) is not int or offset < 0 or type(duration) is not int
            or not 15 <= duration <= 3600 or duration % 15 or offset + duration > 3600):
        raise ValueError('require 15-second multiples within one hour')


def read_audio(path, offset, duration):
    validate_replay_window(offset, duration)
    with open_audio(path) as audio:
        if audio.getnframes() < (offset + duration) * 16000:
            raise ValueError('audio does not cover replay')
        audio.setpos(offset * 16000)
        pcm = audio.readframes(duration * 16000)
    if len(pcm) != duration * 32000:
        raise ValueError('truncated replay audio')
    return pcm


def checked(response):
    response.raise_for_status()
    return response.json()


def inspect_partial_english(parts, content, start, model_hash, text_decode, temperature_zero):
    """Retain verified English even if later translation/transport fails."""
    elapsed, part = parts[0]
    if part.get('event') != 'transcript':
        raise ValueError('first preview event mismatch')
    value = PreviewResult.model_validate(part['value'])
    raw = value.transcription
    if (value.start_sample != start or value.sample_count != (len(content) - 44) // 2
            or value.translation_status != 'not_requested'
            or raw.source.sha256 != digest(content) or raw.source.size_bytes != len(content)
            or raw.model_sha256 != model_hash or raw.decode_timing is None
            or raw.decode_timing.text_token_decode != text_decode
            or raw.decode_timing.vad_policy != 'native' or value.beam_size != 3
            or value.cpu_threads != 2
            or value.decoding_policy != ('temperature_zero' if temperature_zero else 'native_fallback')):
        raise ValueError('first preview source or policy mismatch')
    return {'english_source_binding_valid': True, 'english_first_frame_seconds': elapsed,
            'english_transcript_sha256': text_hash(raw.raw_text)}


def preview(client, pcm, end, clock, model_hash, text_decode, temperature_zero=False):
    start = max(0, end - 9)
    content = wav_chunk(pcm[start * 32000:end * 32000])
    at = time.monotonic()
    item = {'kind': 'preview', 'end_seconds': end, 'window_seconds': end - start,
            'schedule_lag_seconds': at - clock - end, 'input_sha256': digest(content)}
    parts = []
    try:
        with client.stream('POST', '/api/v1/audio/preview', content=content,
                headers={'Content-Type': 'audio/wav'},
                params={'stream': 'true', 'translate': 'true', 'start_sample': start * 16000}) as response:
            if response.status_code == 429:
                return {**item, 'status': 'server_busy', 'http_status': 429}, None
            response.raise_for_status()
            for line in response.iter_lines():
                parts.append((time.monotonic() - at, json.loads(line)))
        raw, metrics = inspect_frames(parts, content, start * 16000, '', None, None, False)
        if (raw.model_sha256 != model_hash or raw.language != 'en'
                or metrics['native_text_token_decode'] != text_decode
                or metrics['beam_size'] != 3 or metrics['cpu_threads'] != 2
                or metrics['decoding_policy'] != ('temperature_zero' if temperature_zero else 'native_fallback')
                or raw.decode_timing is None or raw.decode_timing.vad_policy != 'native'):
            raise ValueError('preview model or policy mismatch')
        return {**item, **metrics, 'status': 'completed', 'source_binding_valid': True,
                'english_first_frame_seconds': parts[0][0],
                'bilingual_completed_seconds': parts[1][0],
                'bilingual_latest_sample_wait_seconds': at + parts[1][0] - clock - end,
                'bilingual_first_sample_wait_seconds': at + parts[1][0] - clock - start,
                'transcript_sha256': text_hash(raw.raw_text)}, None
    except Exception as error:  # noqa: BLE001 - preserve partial evidence without native error text.
        partial_metrics = {}
        if parts:
            try:
                partial_metrics = inspect_partial_english(parts, content, start * 16000,
                                                          model_hash, text_decode, temperature_zero)
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
        return {**item, **partial_metrics, **failure_fields(error, end),
                'failed_request_seconds': time.monotonic() - at}, None


def formal(client, capture, sequence, content, clock, model_hash, text_decode=False):
    start, end = sequence * 15, (sequence + 1) * 15
    at = time.monotonic()
    base = f'/api/v1/captures/{capture}/chunks/{sequence}'
    item = {'kind': 'formal', 'sequence': sequence, 'end_seconds': end,
            'queue_and_upload_wait_seconds': at - clock - end, 'input_sha256': digest(content)}
    try:
        tr = ChunkTranscript.model_validate(checked(client.post(base + '/transcript',
                                                               json={'language': 'en'})))
        english_at = time.monotonic()
        raw = tr.result
        if text_decode and (raw.decode_timing is None or not raw.decode_timing.text_token_decode):
            raise ValueError('formal text decoding policy mismatch')
        if (str(tr.capture_id) != capture or tr.sequence != sequence
                or tr.start_sample != start * 16000 or tr.sample_count != 15 * 16000
                or raw.source.sha256 != digest(content) or raw.source.size_bytes != len(content)
                or raw.model_sha256 != model_hash or raw.language != 'en'):
            raise ValueError('formal transcript source mismatch')
        if raw.raw_text.strip():
            mt = ChunkTranslation.model_validate(checked(client.post(base + '/translation',
                json={'language': 'en', 'source_transcript_sha256': tr.result_sha256})))
            if (str(mt.capture_id) != capture or mt.sequence != sequence
                    or mt.start_sample != tr.start_sample or mt.sample_count != tr.sample_count
                    or mt.source_transcript_sha256 != tr.result_sha256
                    or mt.result.source_text != raw.raw_text
                    or mt.result.source_sha256 != text_hash(raw.raw_text)):
                raise ValueError('formal translation source mismatch')
            item.update(translation_status='completed',
                        translated_text_sha256=text_hash(mt.result.translated_text),
                        translation_inference_seconds=mt.result.inference_seconds)
        else:
            item['translation_status'] = 'empty'
        done = time.monotonic()
        return {**item, 'status': 'completed', 'source_binding_valid': True,
                'asr_inference_seconds': raw.inference_seconds,
                'native_text_token_decode': (raw.decode_timing.text_token_decode
                                             if raw.decode_timing is not None else None),
                'native_alignment_retry_seconds': (raw.decode_timing.alignment_retry_seconds
                                                    if raw.decode_timing is not None else None),
                'english_request_seconds': english_at - at,
                'bilingual_request_seconds': done - at,
                'bilingual_latest_sample_wait_seconds': done - clock - end,
                'bilingual_first_sample_wait_seconds': done - clock - start,
                'transcript_sha256': text_hash(raw.raw_text)}, normalize(raw.raw_text).split()
    except Exception as error:  # noqa: BLE001 - failed native jobs must not become empty successes.
        return {**item, **failure_fields(error, end),
                'failed_request_seconds': time.monotonic() - at}, None


def replay(client, preview_client, formal_client, pcm, duration, model_hash, report,
           text_decode, reference, formal_text_decode=False, preview_model_hash=None,
           preview_temperature_zero=False, *, checkpoint=None, restart=None,
           recovery_faults=False):
    capture = str(uuid4())
    base = '/api/v1/captures/' + capture
    checked(client.post('/api/v1/captures', json={'capture_id': capture, 'title': 'Native paced replay'}))
    checked(client.post(base + '/live-plan', json={'language': 'en', 'translate_chinese': True,
                                                  'summarize_chinese': False}))
    hypotheses, pending, preview_future = {}, [], None
    clock = time.monotonic()
    max_pending = 0
    report.update(last_replay_tick_seconds=0, maximum_pending_formal_chunks=0,
                  capture_id=capture, queue_depth_samples=[], recovery_events=[])

    def record(item):
        report['items'].append(item)
        recent = [row for row in report['items'] if row['kind'] == item['kind']
                  and row['status'] in ('completed', 'failed')][-3:]
        if len(recent) == 3 and all(row['status'] == 'failed' for row in recent):
            report['failure_reason'] = 'three_consecutive_' + item['kind'] + '_failures'
            if checkpoint is not None:
                checkpoint(report)
            raise RuntimeError('consecutive inference failures; bounded replay stopped')

    def collect():
        nonlocal pending
        remaining = []
        for future in pending:
            if not future.done():
                remaining.append(future)
                continue
            item, words = future.result()
            record(item)
            if words is not None:
                hypotheses[item['sequence']] = words
            print(json.dumps(item), flush=True)
        pending = remaining

    with ThreadPoolExecutor(max_workers=1) as formal_pool, ThreadPoolExecutor(max_workers=1) as preview_pool:
        for end in range(3, duration + 1, 3):
            while time.monotonic() < clock + end:
                time.sleep(min(.05, max(0, clock + end - time.monotonic())))
            collect()
            report['last_replay_tick_seconds'] = end
            if preview_future is not None and preview_future.done():
                item, _ = preview_future.result()
                record(item)
                print(json.dumps(item), flush=True)
                preview_future = None
            if end % 15 == 0:
                if len(pending) >= 3:
                    report['failure_reason'] = 'formal_backlog_budget_exceeded'
                    raise RuntimeError('bounded formal backlog exceeded')
                sequence = end // 15 - 1
                if recovery_faults and sequence == duration // 30 and restart is not None:
                    jobs = pending + ([preview_future] if preview_future else [])
                    _, unfinished = wait(jobs, timeout=60)
                    if unfinished:
                        raise TimeoutError('restart drain budget exceeded')
                    collect()
                    if preview_future:
                        item, _ = preview_future.result()
                        record(item)
                        preview_future = None
                    before = checked(client.get(base))
                    started_restart = time.monotonic()
                    restart()
                    after = checked(client.get(base))
                    if before != after:
                        raise ValueError('capture metadata changed across server restart')
                    report['recovery_events'].append({'kind': 'server_restart',
                        'before_sequence': sequence, 'verified': True,
                        'seconds': time.monotonic() - started_restart})
                content = wav_chunk(pcm[(end - 15) * 32000:end * 32000])
                detail = CaptureDetail.model_validate(checked(client.put(base + f'/chunks/{sequence}',
                    content=content, headers={'Content-Type': 'audio/wav'})))
                if recovery_faults and sequence == min(7, duration // 15 - 1):
                    # Ignore the first accepted reply, then repeat the exact request.
                    # This is controlled lost-ack injection, not public-network testing.
                    repeated = CaptureDetail.model_validate(checked(client.put(base + f'/chunks/{sequence}',
                        content=content, headers={'Content-Type': 'audio/wav'})))
                    if repeated != detail:
                        raise ValueError('lost-ack retry changed stored capture')
                    report['recovery_events'].append({'kind': 'discarded_upload_ack',
                        'sequence': sequence, 'verified': True, 'stored_once': True})
                chunk = detail.chunks[-1]
                if (chunk.sequence != sequence or chunk.sha256 != digest(content)
                        or chunk.start_sample != sequence * 240000 or chunk.sample_count != 240000):
                    raise ValueError('upload source mismatch')
                pending.append(formal_pool.submit(formal, formal_client, capture, sequence,
                                                   content, clock, model_hash, formal_text_decode))
                max_pending = max(max_pending, len(pending))
                report['maximum_pending_formal_chunks'] = max_pending
                report['queue_depth_samples'].append({'end_seconds': end,
                    'elapsed_seconds': time.monotonic() - clock, 'pending': len(pending)})
                if checkpoint is not None:
                    checkpoint(report)
            if preview_future is None:
                preview_future = preview_pool.submit(preview, preview_client, pcm, end, clock,
                                                       preview_model_hash or model_hash, text_decode,
                                                       preview_temperature_zero)
            else:
                report['items'].append({'kind': 'preview', 'end_seconds': end, 'status': 'client_busy'})
        futures = pending + ([preview_future] if preview_future else [])
        _, unfinished = wait(futures, timeout=60)
        if unfinished:
            raise TimeoutError('replay drain budget exceeded')
        collect()
        if preview_future:
            item, _ = preview_future.result()
            record(item)
    report.update(wall_clock_replay_and_drain_seconds=time.monotonic() - clock,
                  maximum_pending_formal_chunks=max_pending)
    count = duration // 15
    detail = CaptureDetail.model_validate(checked(client.post(base + '/close',
        json={'expected_chunks': count, 'state': 'completed'})))
    progress = CaptionProgress.model_validate(checked(client.get(base + '/progress',
        params={'include_translation': 'true', 'language': 'en'})))
    if (detail.chunk_count != count or detail.total_samples != duration * 16000
            or len(progress.transcripts.completed) != count or progress.translations is None
            or len(progress.translations.entries) != count
            or any(e.state not in ('completed', 'empty') for e in progress.translations.entries)):
        raise ValueError('incomplete archived caption progress')
    for chunk in detail.chunks:
        response = client.get(base + f'/chunks/{chunk.sequence}/audio')
        response.raise_for_status()
        if digest(response.content) != chunk.sha256:
            raise ValueError('archived audio mismatch')
    report.update(archived_chunks_verified=count, archived_total_samples=detail.total_samples,
                  archived_transcripts=len(progress.transcripts.completed),
                  archived_translations=sum(e.state == 'completed' for e in progress.translations.entries))
    if len(hypotheses) == count:
        ref = [word for words in reference.references for word in words]
        hyp = [word for sequence in range(count) for word in hypotheses[sequence]]
        if max(len(ref), len(hyp)) <= 2000:
            report['publisher_caption_global_wer'] = errors(ref, hyp).model_dump()
        else:
            counts = [errors(reference.references[i], hypotheses[i]) for i in range(count)]
            totals = {key: sum(getattr(c, key) for c in counts)
                      for key in ('reference_units', 'substitutions', 'deletions', 'insertions')}
            report['publisher_caption_segmented_wer'] = dict(totals,
                error_rate=sum(totals[k] for k in ('substitutions', 'deletions', 'insertions')) / totals['reference_units'],
                scope='15-second cue-midpoint segments; not whole-recording global WER')
    if restart is not None:
        restart()
        reopened = CaptureDetail.model_validate(checked(client.get(base)))
        restored_progress = CaptionProgress.model_validate(checked(client.get(base + '/progress',
            params={'include_translation': 'true', 'language': 'en'})))
        if reopened != detail or restored_progress != progress:
            raise ValueError('saved capture or captions changed after reopen')
        for chunk in reopened.chunks:
            response = client.get(base + f'/chunks/{chunk.sequence}/audio')
            response.raise_for_status()
            if digest(response.content) != chunk.sha256:
                raise ValueError('reopened audio mismatch')
        report['reopen_after_server_restart_verified'] = True
    if any(item['status'] == 'failed' for item in report['items']):
        raise RuntimeError('native replay request failure')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'captions', 'caption-source', 'asr-model', 'translation-model', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=300)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--text-decode', action='store_true')
    parser.add_argument('--startup-warmup', action='store_true')
    parser.add_argument('--pipeline-warmup', action='store_true')
    parser.add_argument('--formal-text-decode', action='store_true')
    parser.add_argument('--shared-asr-lane', action='store_true')
    parser.add_argument('--allow-preview-during-formal', action='store_true',
                        help='Measure existing concurrent preview policy; requires no shared lane')
    parser.add_argument('--preview-asr-model', type=Path)
    parser.add_argument('--preview-temperature-zero', action='store_true')
    parser.add_argument('--preview-formal-wait-seconds', type=float, default=0)
    parser.add_argument('--preview-alignment-first', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--verify-reopen', action='store_true')
    parser.add_argument('--recovery-faults', action='store_true',
                        help='Discard an accepted upload reply and restart at midpoint')
    args = parser.parse_args()
    if not 0 <= args.preview_formal_wait_seconds <= 10:
        raise ValueError('bounded preview wait must be between zero and ten seconds')
    if args.shared_asr_lane and args.allow_preview_during_formal:
        raise ValueError('concurrent preview cannot use the shared ASR lane')
    if args.recovery_faults and not args.verify_reopen:
        raise ValueError('recovery injection requires restart verification')
    if args.output.exists():
        raise ValueError('new report path required')
    pcm = read_audio(args.audio, args.offset, args.seconds)
    reference = load(args.captions, args.caption_source, args.seconds * 16000, 15, args.offset)
    if not 1 <= sum(map(len, reference.references)) <= 20000:
        raise ValueError('caption scoring budget exceeded')
    hashes = {}
    preview_model = args.preview_asr_model or args.asr_model
    for name, path in [('audio', args.audio), ('asr_weights', args.asr_model / 'model.bin'),
                       ('preview_asr_weights', preview_model / 'model.bin'),
                       ('translation_weights', args.translation_model / 'model.bin')]:
        with path.open('rb') as stream:
            hashes[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    report = {'schema_version': '1', 'status': 'incomplete', 'items': [],
              'scope': 'native_wall_clock_capture_and_preview_loopback_http',
              'audio_offset_seconds': args.offset, 'unique_audio_seconds': args.seconds,
              'hashes': hashes, 'caption_source': reference.source,
              'preview_text_decode_enabled': args.text_decode,
              'preview_temperature_zero_enabled': args.preview_temperature_zero,
              'preview_startup_warmup_enabled': args.startup_warmup,
              'pipeline_startup_warmup_enabled': args.pipeline_warmup,
              'formal_text_decode_enabled': args.formal_text_decode,
              'shared_asr_lane_enabled': args.shared_asr_lane,
              'preview_formal_priority_enabled': not args.allow_preview_during_formal,
              'preview_formal_wait_seconds': args.preview_formal_wait_seconds,
              'preview_alignment_first_enabled': args.preview_alignment_first,
              'preview_beam_size': 3, 'preview_cpu_threads': 2,
              'formal_asr_profile': ('beam5 short-English text decode, native VAD, CPU2'
                                    if args.formal_text_decode else
                                    'unchanged native defaults; isolated preview model worker'),
              'measurement_harness_sha256': digest(Path(__file__).read_bytes()),
              'browser_or_microphone_measured': False, 'public_network_measured': False,
              'english_first_frames_preserved_on_failure': True,
              'one_hour_endurance_verified': False, 'translation_quality_verified': False,
              'accuracy_improvement_verified': False, 'personally_audio_reviewed': False}
    def checkpoint(value):
        path = args.output.with_suffix('.checkpoint.json')
        temporary = path.with_suffix('.partial')
        temporary.write_text(json.dumps(value, separators=(',', ':')) + '\n')
        temporary.replace(path)
    checkpoint(report)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        env = {k: v for k, v in os.environ.items() if not k.startswith('LECTURE_COPILOT_')}
        settings = {'ENABLE_LIVE_PREVIEW': 'true', 'PREVIEW_BEAM_SIZE': '3', 'PREVIEW_CPU_THREADS': '2',
                    'ENABLE_PREVIEW_ALIGNMENT_FIRST': str(args.preview_alignment_first).lower(),
                    'ENABLE_PREVIEW_TEXT_DECODE': str(args.text_decode).lower(),
                    'ENABLE_PREVIEW_TEMPERATURE_ZERO': str(args.preview_temperature_zero).lower(),
                    'ENABLE_PREVIEW_STARTUP_WARMUP': str(args.startup_warmup).lower(),
                    'ENABLE_PIPELINE_STARTUP_WARMUP': str(args.pipeline_warmup).lower(),
                    'ENABLE_FORMAL_TEXT_DECODE': str(args.formal_text_decode).lower(),
                    'ENABLE_SHARED_ASR_LANE': str(args.shared_asr_lane).lower(),
                    'ENABLE_PREVIEW_FORMAL_PRIORITY': str(not args.allow_preview_during_formal).lower(),
                    'PREVIEW_FORMAL_WAIT_SECONDS': str(args.preview_formal_wait_seconds),
                    'ASR_MODEL_PATH': str(args.asr_model.resolve()),
                    'PREVIEW_ASR_MODEL_PATH': str(preview_model.resolve()),
                    'TRANSLATION_MODEL_PATH': str(args.translation_model.resolve()),
                    'SESSION_DATABASE_PATH': str(data / 'sessions.sqlite3'),
                    'COURSE_DATABASE_PATH': str(data / 'courses.sqlite3')}
        env.update({'LECTURE_COPILOT_' + k: v for k, v in settings.items()})
        with (data / 'server.log').open('w') as log:
            at = time.monotonic()
            server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'lecture_copilot.main:app',
                '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'],
                cwd=Path(__file__).resolve().parents[1], env=env, stdout=log, stderr=log)
            def stop_server():
                server.terminate()
                try:
                    server.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

            def restart_server():
                nonlocal server
                stop_server()
                server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'lecture_copilot.main:app',
                    '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'],
                    cwd=Path(__file__).resolve().parents[1], env=env, stdout=log, stderr=log)
                started_restart = time.monotonic()
                with httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=3, trust_env=False) as probe:
                    while server.poll() is None and time.monotonic() - started_restart < 120:
                        try:
                            if probe.get('/api/v1/health').status_code == 200:
                                return
                        except httpx.HTTPError:
                            pass
                        time.sleep(.1)
                raise RuntimeError('restart readiness budget exceeded')
            try:
                client_args = {'base_url': f'http://127.0.0.1:{port}', 'timeout': 60, 'trust_env': False}
                with httpx.Client(**client_args) as client, httpx.Client(**client_args) as pc, httpx.Client(**client_args) as fc:
                    while True:
                        if server.poll() is not None or time.monotonic() - at > (120 if args.pipeline_warmup else 45):
                            raise RuntimeError('startup budget exceeded')
                        try:
                            if client.get('/api/v1/health').status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(.05)
                    report['startup_ready_seconds'] = time.monotonic() - at
                    replay(client, pc, fc, pcm, args.seconds, hashes['asr_weights'], report,
                           args.text_decode, reference, args.formal_text_decode,
                           hashes['preview_asr_weights'], args.preview_temperature_zero,
                           checkpoint=checkpoint, restart=restart_server if args.verify_reopen else None,
                           recovery_faults=args.recovery_faults)
                    report['status'] = 'completed'
                    report['one_hour_native_capture_verified'] = (
                        args.seconds == 3600 and report['wall_clock_replay_and_drain_seconds'] >= 3600)
            except Exception as error:  # noqa: BLE001 - save failure evidence and always reap the server.
                report.update(failure_fields(error, None))
            finally:
                stop_server()
                checkpoint(report)
        report['cleanup_completed'] = True
    for kind, fields in [('preview', ('english_first_frame_seconds', 'bilingual_completed_seconds',
            'bilingual_latest_sample_wait_seconds', 'bilingual_first_sample_wait_seconds')),
            ('formal', ('queue_and_upload_wait_seconds', 'english_request_seconds',
            'bilingual_request_seconds', 'bilingual_latest_sample_wait_seconds',
            'bilingual_first_sample_wait_seconds'))]:
        items = [i for i in report['items'] if i['kind'] == kind]
        report[kind + '_status_counts'] = {s: sum(i['status'] == s for i in items)
                                          for s in sorted({i['status'] for i in items})}
        report[kind + '_latency_seconds'] = {f: distribution([i[f] for i in items if f in i]) for f in fields}
    report['preview_arrival_cadence'] = analyze_cadence(report)
    with args.output.open('x') as stream:
        json.dump(report, stream, separators=(',', ':'))
        stream.write('\n')
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

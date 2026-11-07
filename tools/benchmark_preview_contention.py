"""Bounded native formal/preview contention study on operator-provided public audio."""
import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk


def excerpt(path, offset):
    with open_audio(path) as audio:
        if audio.getnframes() < (offset + 15) * 16000:
            raise ValueError('fifteen-second excerpt unavailable')
        audio.setpos(offset * 16000)
        pcm = audio.readframes(15 * 16000)
    if len(pcm) != 15 * 32000:
        raise ValueError('truncated excerpt')
    return wav_chunk(pcm), wav_chunk(pcm[3 * 32000:12 * 32000])


def formal(client, content):
    start = time.monotonic()
    response = client.post('/api/v1/audio/transcribe',
        files={'file': ('formal.wav', content, 'audio/wav')}, data={'language': 'en'})
    response.raise_for_status()
    duration = time.monotonic() - start
    raw = TranscriptionResult.model_validate(response.json())
    if (raw.source.sha256 != hashlib.sha256(content).hexdigest()
            or raw.source.size_bytes != len(content) or raw.duration_seconds != 15
            or raw.corrected_text is not None):
        raise ValueError('formal source mismatch')
    return {'formal_completed_seconds': duration,
            'formal_native_seconds': raw.inference_seconds,
            'formal_input_sha256': raw.source.sha256,
            'formal_transcript_sha256': hashlib.sha256(raw.raw_text.encode()).hexdigest()}


def preview(client, content):
    start = time.monotonic()
    response = client.post('/api/v1/audio/preview?start_sample=48000&stream=true&translate=true',
        content=content, headers={'Content-Type': 'audio/wav'})
    elapsed = time.monotonic() - start
    if response.status_code == 429:
        return {'preview_status': 429, 'preview_request_seconds': elapsed}
    response.raise_for_status()
    parts = [json.loads(line) for line in response.text.splitlines()]
    if [part['event'] for part in parts] != ['transcript', 'completed']:
        raise ValueError('preview frame order')
    from lecture_copilot.capture.preview import PreviewResult
    first, last = [PreviewResult.model_validate(part['value']) for part in parts]
    if (first.transcription != last.transcription or last.start_sample != 48000
            or last.sample_count != 144000
            or last.transcription.source.sha256 != hashlib.sha256(content).hexdigest()
            or last.translation_status not in ('completed', 'empty')):
        raise ValueError('preview source mismatch')
    return {'preview_status': 200, 'preview_request_seconds': elapsed,
            'preview_native_seconds': last.transcription.inference_seconds,
            'preview_transcript_sha256': hashlib.sha256(last.transcription.raw_text.encode()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'asr-model', 'translation-model', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--priority', action='store_true')
    parser.add_argument('--source-id', required=True)
    parser.add_argument('--offsets', type=int, nargs='+', default=[915, 2715])
    parser.add_argument('--trials', type=int, choices=(1, 2, 3), default=3)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}', args.source_id):
        raise ValueError('bounded source identifier required')
    if args.output.exists() or not 1 <= len(args.offsets) <= 3 or any(not 0 <= x <= 3585 for x in args.offsets):
        raise ValueError('new output and bounded offsets required')
    audio = {offset: excerpt(args.audio, offset) for offset in args.offsets}
    root = Path(__file__).resolve().parents[1]
    report = {'scope': 'native_formal_preview_contention_loopback_tcp',
        'source_id': args.source_id, 'priority_enabled': args.priority,
        'actual_browser_latency_measured': False, 'accuracy_improvement_verified': False,
        'commercial_acceptance_verified': False, 'items': [], 'warmups': [],
        'native_asr': 'faster-whisper-small, CPU int8, formal beam5/threads2, preview beam3/threads2',
        'translation': 'opus-mt-en-zh, CPU int8, beam2/threads2',
        'overlap_schedule': 'formal request then 250ms delay then one preview; not real-time capture',
        'model_manifest_reference': 'mit-804-lecture2-acquisition.json'}
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        env = dict(os.environ, LECTURE_COPILOT_ENABLE_LIVE_PREVIEW='true',
            LECTURE_COPILOT_ENABLE_PREVIEW_FORMAL_PRIORITY=str(args.priority).lower(),
            LECTURE_COPILOT_PREVIEW_BEAM_SIZE='3', LECTURE_COPILOT_PREVIEW_CPU_THREADS='2',
            LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST='true',
            LECTURE_COPILOT_ENABLE_PREVIEW_WORD_AGREEMENT='false',
            LECTURE_COPILOT_ENABLE_PREVIEW_TEMPERATURE_ZERO='false',
            LECTURE_COPILOT_ASR_REUSE_WORKER='true',
            LECTURE_COPILOT_TRANSLATION_REUSE_WORKER='true',
            LECTURE_COPILOT_ASR_MODEL_PATH=str(args.asr_model.resolve()),
            LECTURE_COPILOT_TRANSLATION_MODEL_PATH=str(args.translation_model.resolve()),
            LECTURE_COPILOT_SESSION_DATABASE_PATH=str(data/'sessions.sqlite3'),
            LECTURE_COPILOT_COURSE_DATABASE_PATH=str(data/'courses.sqlite3'))
        env.pop('LECTURE_COPILOT_NETWORK_ORIGIN', None)
        env.pop('LECTURE_COPILOT_NETWORK_ACCESS_TOKEN', None)
        with (data/'server.log').open('w') as log:
            server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'lecture_copilot.main:app',
                '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'],
                cwd=root, env=env, stdout=log, stderr=log)
            try:
                with httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=45, trust_env=False) as client:
                    deadline = time.monotonic() + 15
                    while True:
                        if server.poll() is not None or time.monotonic() > deadline:
                            raise RuntimeError('server startup failed')
                        try:
                            if client.get('/api/v1/health').is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.1)
                    # Warm both independent model processes before measuring contention.
                    first = audio[args.offsets[0]]
                    report['warmups'] = [formal(client, first[0]), preview(client, first[1])]
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        for trial in range(args.trials):
                            for offset in (args.offsets if trial % 2 == 0 else args.offsets[::-1]):
                                content, window = audio[offset]
                                future = pool.submit(formal, client, content)
                                time.sleep(0.25)
                                if future.done():
                                    raise RuntimeError('formal request finished before overlap')
                                result = preview(client, window)
                                result.update(future.result(timeout=45), audio_offset_seconds=offset, trial=trial + 1)
                                if result['preview_status'] != (429 if args.priority else 200):
                                    raise RuntimeError('contention admission mismatch')
                                report['items'].append(result)
                                print(json.dumps({'offset': offset, 'trial': trial + 1,
                                    'formal_seconds': result['formal_completed_seconds'],
                                    'preview_status': result['preview_status']}), flush=True)
                    # Recovery must actually run inference and translate after formal work.
                    report['recovery'] = preview(client, first[1])
            finally:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            report['archive_created'] = (data/'sessions.sqlite3').exists()
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()

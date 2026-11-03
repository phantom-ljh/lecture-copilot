"""Bounded replay of the exact failed public preview; never promote a model policy."""
import hashlib
import json
import time
import wave
from pathlib import Path

from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_balanced_preview_worker
from lecture_copilot.classroom_benchmark import wav_chunk


def main():
    out = Path('benchmarks/delivery-round4-20261103/exact-window-diagnostic.json')
    if out.exists():
        raise FileExistsError(out)
    with wave.open('/tmp/lecture-round4-native/one-hour.wav', 'rb') as audio:
        audio.setpos(261 * 16000)
        content = wav_chunk(audio.readframes(9 * 16000))
    digest = hashlib.sha256(content).hexdigest()
    assert digest == 'a441b8ed196cc6700e69082d6bd3e228bda1e2c8e08cbbc5affa1fc606359f2e'
    report = {'input_sha256': digest, 'source_seconds': [261, 270],
              'scope': 'isolated ASR, same native fallback/beam3/two threads; no HTTP or concurrent formal work',
              'timeout_seconds': 15, 'attempts': []}
    service = WarmTranscriptionService(Path('/tmp/lecture-round4-native/models/faster-whisper-small'),
                                       15, worker_target=serve_balanced_preview_worker)
    try:
        for _ in range(2):
            at = time.monotonic()
            try:
                result = service.transcribe('preview.wav', content, 'en', preview_start_sample=261 * 16000)
                item = {'status': 'completed', 'result': result.model_dump(mode='json')}
            except Exception as error:
                item = {'status': 'failed', 'error_type': type(error).__name__}
            item['wall_seconds'] = time.monotonic() - at
            report['attempts'].append(item)
            out.write_text(json.dumps(report, indent=2) + '\n')
    finally:
        service.close()


if __name__ == '__main__':
    main()

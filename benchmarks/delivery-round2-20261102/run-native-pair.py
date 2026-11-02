"""Reproduce the round-two pair after verified acquisition; run sequentially."""
import json
import subprocess
import sys
import time
from pathlib import Path

root = Path('/tmp/lecture-round2-native')
out = Path('benchmarks/delivery-round2-20261102')
started = time.monotonic()
while not (root/'retest-status.json').exists():
    if time.monotonic() - started > 900:
        raise TimeoutError('initial native retest did not finish')
    time.sleep(1)
assert json.loads((root/'retest-status.json').read_text())['status'] == 'completed'
common = ['--audio', str(root/'sample.wav'), '--asr-model', str(root/'models/faster-whisper-small'),
          '--translation-model', str(root/'models/opus-mt-en-zh'),
          '--captions', str(root/'public-corpus/mit-804-lecture2/captions.vtt'),
          '--caption-source', 'benchmarks/public-caption-sources/mit-804-lecture2.json',
          '--seconds', '120', '--text-decode', '--startup-warmup', '--pipeline-warmup',
          '--formal-text-decode', '--preview-temperature-zero']
for name, model in [('small-preview-v2', root/'models/faster-whisper-small'),
                    ('base-preview-v2', Path('/tmp/lecture-round2-preview'))]:
    command = [sys.executable, 'tools/measure_native_resources.py', '--output',
               str(out/f'{name}-resources.json'), '--timeout', '360', '--', sys.executable,
               '-m', 'tools.benchmark_live_capture', *common, '--preview-asr-model', str(model),
               '--output', str(out/f'{name}.json')]
    print(json.dumps(command), flush=True)
    with (out/f'{name}.log').open('w') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    print(name, result.returncode, flush=True)
    if result.returncode:
        raise SystemExit(result.returncode)
command = [sys.executable, 'tools/benchmark_preview_models.py', '--audio', str(root/'sample.wav'),
           '--captions', str(root/'public-corpus/mit-804-lecture2/captions.vtt'),
           '--caption-source', 'benchmarks/public-caption-sources/mit-804-lecture2.json',
           '--baseline', str(root/'models/faster-whisper-small'),
           '--candidate', '/tmp/lecture-round2-preview', '--seconds', '120',
           '--baseline-temperature-zero', '--candidate-temperature-zero',
           '--output', str(out/'paired-preview-quality.json')]
print(json.dumps(command), flush=True)
with (out/'paired-preview-quality.log').open('w') as log:
    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=360)
raise SystemExit(result.returncode)

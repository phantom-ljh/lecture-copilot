"""Replay the same archived 90 seconds once per policy; refuse to overwrite evidence."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('policy', choices=('strict', 'bounded', 'hour-1', 'hour-2'))
args = parser.parse_args()
out = Path(__file__).resolve().parent
assets = Path('/tmp/lecture-round7-native')
assert json.loads((out / 'acquisition.json').read_text())['status'] == 'completed'
budget = 0 if args.policy == 'strict' else 3
endurance = args.policy.startswith('hour-')
cmd = [sys.executable, 'tools/measure_native_resources.py', '--timeout', '3900' if endurance else '240',
       '--interval', '2' if endurance else '1', '--output', str(out / f'{args.policy}-resources.json'),
       '--', sys.executable, '-m', 'tools.benchmark_live_capture',
       '--audio', str(assets / 'one-hour.wav'), '--asr-model', str(assets / 'models/faster-whisper-small'),
       '--translation-model', str(assets / 'models/opus-mt-en-zh'),
       '--captions', str(assets / 'public-corpus/mit-804-lecture2/captions.vtt'),
       '--caption-source', 'benchmarks/public-caption-sources/mit-804-lecture2.json',
       '--offset', '0' if endurance else '300', '--seconds', '3600' if endurance else '90', '--text-decode', '--no-preview-alignment-first',
       '--verify-reopen', '--preview-formal-wait-seconds', str(budget),
       '--output', str(out / f'{args.policy}.json')]
if args.policy == 'hour-2':
    cmd.append('--recovery-faults')
with (out / f'{args.policy}.log').open('x') as log:
    process = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
raise SystemExit(process.returncode)

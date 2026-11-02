"""Repeat the base-preview configuration with only formal-priority policy changed."""
import json
import subprocess
import time
from pathlib import Path

out = Path('benchmarks/delivery-round2-20261102')
started = time.monotonic()
while not (out/'paired-preview-quality.json').exists():
    if time.monotonic() - started > 600:
        raise TimeoutError('paired native run did not finish')
    time.sleep(1)
assert json.loads((out/'paired-preview-quality.json').read_text())['status'] == 'completed'
commands = [json.loads(line) for line in (out/'pair-driver-v2.log').read_text().splitlines()
            if line.startswith('[')]
base = next(command for command in commands
            if any('base-preview-v2-resources.json' in word for word in command))
command = [word.replace('base-preview-v2', 'base-preview-concurrent') for word in base]
command.append('--allow-preview-during-formal')
print(json.dumps(command), flush=True)
with (out/'base-preview-concurrent.log').open('w') as log:
    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
raise SystemExit(result.returncode)

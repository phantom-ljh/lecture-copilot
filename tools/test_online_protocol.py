"""File-backed stdlib test runner, including Windows-compatible spawn workers."""
import argparse
import hashlib
import io
import json
import platform
import time
import unittest
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): raise ValueError('new validation report required')
    started = time.monotonic()
    suite = unittest.defaultTestLoader.discover('tests', pattern='test_online_*.py')
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    print(stream.getvalue())
    files = [*Path('src/lecture_copilot/asr').glob('*online*.py'),
             Path('src/lecture_copilot/api/online_asr.py'),
             *Path('tests').glob('test_online_*.py'), Path('tools/test_online_protocol.py'),
             Path('tools/benchmark_online_asr.py'), Path('tools/benchmark_online_control.py'),
             Path('src/lecture_copilot/main.py'), Path('src/lecture_copilot/config.py'),
             Path('pyproject.toml')]
    report = {'schema_version': '1', 'scope': 'stdlib_online_protocol_adapter_and_process_tests',
        'python': platform.python_version(), 'tests': result.testsRun,
        'passed': result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
        'failures': len(result.failures), 'errors': len(result.errors), 'skipped': len(result.skipped),
        'skips': [{'test': str(test), 'reason': why} for test, why in result.skipped],
        'elapsed_seconds': time.monotonic() - started,
        'source_sha256': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        'native_sherpa_inference_measured': False, 'model_weights_acquired': False,
        'full_existing_python_suite_run': False,
        'notes': ['Native adapter contract uses synthetic recognizers; NumPy conversion is real.',
            'Real spawned workers use synthetic decoders; crashes, timeout and invalid outputs are exercised.',
            ('Some Web/config/lifespan cases were skipped; see the recorded skip reasons.'
             if result.skipped else
             'Web/config/lifespan integration cases executed with the installed dependencies.')]}
    with args.output.open('x') as output:
        json.dump(report, output, indent=2); output.write('\n')
    return int(not result.wasSuccessful())


if __name__ == '__main__': raise SystemExit(main())

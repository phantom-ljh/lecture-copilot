import json
import os
import subprocess
import sys


def test_real_backend_upload_reconciliation_and_audio_integrity(tmp_path):
    output = tmp_path / 'upload.json'
    result = subprocess.run(['node', 'tools/benchmark_capture_upload.cjs', str(output)],
                            check=False, capture_output=True, text=True, timeout=30,
                            env={**os.environ, 'LECTURE_COPILOT_BENCHMARK_PYTHON': sys.executable})
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(output.read_text())
    assert report['actual_backend'] and not report['native_model_executed']
    cases = {item['fault']: item for item in report['items']}
    assert len(cases) == 8
    for name in ('after_save', 'before_save'):
        assert cases[name]['continued_recording']
        assert cases[name]['verified_audio_chunks'] == 3
        assert cases[name]['final_phase'] == 'done'
    assert cases['after_save']['put_sequences'] == [0, 1, 2]
    assert cases['before_save']['put_sequences'] == [0, 1, 1, 2]
    for name in ('persistent', 'changed_prefix', 'wrong_current', 'bad_json', 'http503', 'abandoned'):
        assert not cases[name]['continued_recording']
        assert cases[name]['unconfirmed_chunks_retained'] == 1

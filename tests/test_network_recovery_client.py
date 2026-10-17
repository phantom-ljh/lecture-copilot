import subprocess
import json


def test_controlled_network_interruption_and_recovery():
    result = subprocess.run(['node', 'tests/js/classroom_network_recovery.cjs'],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'passed 17 controlled network checks' in result.stdout


def test_real_loopback_resets_and_stalled_preview(tmp_path):
    output = tmp_path / 'faults.json'
    result = subprocess.run(['node', 'tools/benchmark_network_faults.cjs', str(output)],
                            capture_output=True, text=True, timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(output.read_text())
    assert len(report['items']) == 3 and report['real_tcp']
    assert not report['native_model_executed']
    assert report['items'][0]['formal_posts'] == 1
    assert report['items'][2]['next_window_completed']

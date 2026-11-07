import json
import subprocess


def test_controlled_network_interruption_and_recovery():
    result = subprocess.run(['node', 'tests/js/classroom_network_recovery.cjs'],
                            check=False, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'passed 21 controlled network checks' in result.stdout


def test_real_loopback_resets_and_stalled_preview(tmp_path):
    output = tmp_path / 'faults.json'
    result = subprocess.run(['node', 'tools/benchmark_network_faults.cjs', str(output)],
                            check=False, capture_output=True, text=True, timeout=35)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(output.read_text())
    assert len(report['items']) == 4 and report['real_tcp']
    assert not report['native_model_executed']
    assert report['items'][0]['formal_posts'] == 1
    assert report['items'][2]['next_window_completed']
    assert report['items'][3]['recovered_outages'] == 4
    assert report['items'][3]['duplicate_posts'] == 0

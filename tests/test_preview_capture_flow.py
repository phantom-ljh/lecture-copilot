import subprocess


def test_real_capture_worklet_and_client_handoff_does_not_wait_for_network():
    result = subprocess.run(['node', 'tests/js/preview_capture_flow.cjs'], check=False,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'capture/worklet/client flow passed' in result.stdout

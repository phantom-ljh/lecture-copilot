import subprocess


def test_provisional_preview_client_source_binding_bounded_queue_and_stale_suppression():
    result = subprocess.run(['node', 'tests/js/classroom_preview.cjs'], check=False, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'passed 33' in result.stdout

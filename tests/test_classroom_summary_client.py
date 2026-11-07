import shutil
import subprocess
from pathlib import Path

import pytest


def test_summary_client_quotes_serial_resume_cancellation_and_bounds():
    if not shutil.which('node'):
        pytest.skip('Node is required for the browser-independent summary contract')
    result = subprocess.run(['node', 'tests/js/classroom_summaries.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '7 classroom summary checks passed' in result.stdout

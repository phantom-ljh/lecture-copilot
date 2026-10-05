import shutil
import subprocess
from pathlib import Path

import pytest


def test_live_scheduler_contract():
    if not shutil.which('node'):
        pytest.skip('Node is required for live scheduling contracts')
    result = subprocess.run(['node', 'tests/js/classroom_live.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '16 live checks passed' in result.stdout


def test_live_review_reader_contract():
    if not shutil.which('node'):
        pytest.skip('Node is required for live review contracts')
    result = subprocess.run(['node', 'tests/js/classroom_live_review.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '18 live review checks passed' in result.stdout

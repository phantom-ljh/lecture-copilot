import shutil
import subprocess
from pathlib import Path

import pytest


def test_combined_caption_progress_contract():
    if not shutil.which('node'):
        pytest.skip('Node is required for caption progress contracts')
    result = subprocess.run(['node', 'tests/js/caption_progress.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, check=False, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'combined progress contracts passed' in result.stdout

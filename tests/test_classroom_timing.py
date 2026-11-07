import shutil
import subprocess
from pathlib import Path

import pytest


def test_bounded_classroom_timings_and_private_content_exclusion():
    if not shutil.which('node'):
        pytest.skip('Node required for classroom timing contracts')
    result = subprocess.run(
        ['node', 'tests/js/classroom_timing.cjs'],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

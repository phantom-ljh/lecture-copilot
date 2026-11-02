"""Bounded summary ownership while new audio reaches the caption pipeline."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_summary_does_not_block_new_captions():
    if not shutil.which('node'):
        pytest.skip('Node is required for scheduler tests')
    result = subprocess.run(
        ['node', 'tests/js/classroom_summary_overlap.cjs'],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '6 summary overlap checks passed' in result.stdout

import shutil
import subprocess
from pathlib import Path

import pytest


def test_bounded_export_response_source_validation_and_cancellation():
    if not shutil.which('node'):
        pytest.skip('Node is required for export client contract')
    result = subprocess.run(['node', 'tests/js/classroom_export.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_subtitle_source_timing_encoding_and_budget_contract():
    if not shutil.which('node'):
        pytest.skip('Node is required for subtitle client contract')
    result = subprocess.run(['node', 'tests/js/classroom_subtitles.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

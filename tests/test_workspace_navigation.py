import shutil
import subprocess
from pathlib import Path

import pytest


def test_workspace_navigation_keeps_hidden_feature_state():
    if not shutil.which('node'):
        pytest.skip('Node required for workspace navigation checks')
    result = subprocess.run(
        ['node', 'tests/js/workspace_navigation.cjs'],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

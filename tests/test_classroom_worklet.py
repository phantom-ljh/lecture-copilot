import shutil
import subprocess
from pathlib import Path

import pytest


def test_classroom_worklet_sample_continuity_and_flush():
    if not shutil.which("node"):
        pytest.skip("Node is required for deterministic AudioWorklet contract checks")
    result = subprocess.run(["node", "tests/js/classroom_worklet.cjs"],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "12 classroom worklet checks passed" in result.stdout

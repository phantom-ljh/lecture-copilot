"""Deterministic translation scheduling and source binding without model dependencies."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for translation verification")
def test_translation_scheduling_source_binding_and_cancellation():
    result = subprocess.run(
        ["node", "--test", str(Path(__file__).parent / "js" / "live_translation.cjs")],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

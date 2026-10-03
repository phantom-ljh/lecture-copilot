import shutil
import subprocess
from pathlib import Path

import pytest


def test_classroom_transcript_contract_and_serial_resumable_queue():
    if not shutil.which("node"):
        pytest.skip("Node is required for the browser-independent queue contract")
    result = subprocess.run(["node", "tests/js/classroom_transcripts.cjs"],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "8 classroom transcript checks passed" in result.stdout

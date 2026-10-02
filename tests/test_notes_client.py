import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(
    not shutil.which("node"), reason="Node required for browser client verification"
)
def test_notes_client_checks_source_boundaries_and_aborted_responses():
    result = subprocess.run(
        ["node", "--test", str(Path(__file__).parent / "js" / "notes_client.cjs")],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

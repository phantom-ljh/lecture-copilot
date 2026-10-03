import shutil
import subprocess
from pathlib import Path

import pytest


def test_browser_timestamp_lookup_contract():
    if not shutil.which("node"):
        pytest.skip("Node.js is required for browser timestamp lookup tests")
    completed = subprocess.run(
        ["node", "--test", str(Path(__file__).parent / "js" / "transcript_timeline.cjs")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

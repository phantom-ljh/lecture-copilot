import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for audio byte budget tests")
def test_session_audio_client_contract():
    result = subprocess.run(
        ["node", "--test", str(Path(__file__).parent / "js" / "session_audio_client.cjs")],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for whole classroom audio")
def test_whole_classroom_audio_contract():
    result = subprocess.run(
        ["node", str(Path(__file__).parent / "js" / "classroom_whole_audio.cjs")],
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

"""Bounded recovery without a microphone, model, or hosted Actions runner."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node required for caption recovery checks')
def test_bounded_caption_recovery_and_lifecycle():
    result = subprocess.run(
        ['node', '--test', str(Path(__file__).parent / 'js' / 'live_caption_recovery.cjs')],
        check=False, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr

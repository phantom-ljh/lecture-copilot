import shutil
import subprocess
from pathlib import Path

import pytest


def test_source_bound_queue_export_and_unicode_eligibility():
    if not shutil.which('node'):
        pytest.skip('Node is required for translation client checks')
    result = subprocess.run(['node', 'tests/js/classroom_translations.cjs'],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

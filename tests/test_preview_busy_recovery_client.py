import subprocess
from types import SimpleNamespace

import pytest

from lecture_copilot.config import Settings


def test_bounded_busy_recovery_cancellation_and_source_binding():
    result = subprocess.run(['node', 'tests/js/preview_busy_recovery.cjs'], check=False,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'passed 19' in result.stdout


@pytest.mark.parametrize('enabled', [False, True])
def test_busy_recovery_requires_explicit_operator_opt_in(monkeypatch, enabled):
    monkeypatch.delenv('LECTURE_COPILOT_ENABLE_PREVIEW_BUSY_RECOVERY', raising=False)
    assert Settings(_env_file=None).enable_preview_busy_recovery is False
    monkeypatch.setenv('LECTURE_COPILOT_ENABLE_PREVIEW_BUSY_RECOVERY', str(enabled).lower())
    assert Settings(_env_file=None).enable_preview_busy_recovery is enabled


def test_busy_recovery_over_actual_http_with_synthetic_inference():
    result = subprocess.run(['node', 'tests/js/preview_busy_tcp.cjs'], check=False,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"passed_scenarios":4' in result.stdout


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('preview', [False, True])
@pytest.mark.parametrize('asr', [False, True])
def test_ui_advertises_recovery_only_when_all_prerequisites_hold(monkeypatch, enabled, preview, asr):
    from lecture_copilot.api import ui
    from lecture_copilot.config import settings
    monkeypatch.setattr(settings, 'enable_preview_busy_recovery', enabled)
    monkeypatch.setattr(settings, 'enable_live_preview', preview)
    monkeypatch.setattr(ui, 'asr_setup', lambda _: SimpleNamespace(available=asr))
    assert ui.workspace_config()['preview_busy_recovery_available'] is (enabled and preview and asr)

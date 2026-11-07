from pathlib import Path
from types import SimpleNamespace

import pytest

from lecture_copilot.capture import preview
from lecture_copilot.config import Settings


@pytest.mark.parametrize('override', [None, Path('english-preview')])
def test_preview_uses_explicit_model_without_changing_formal_path(monkeypatch, override):
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService', lambda path, *args, **kw: calls.append(path))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *args: None)
    config = SimpleNamespace(asr_model_path=Path('multilingual-formal'),
                             preview_asr_model_path=override, translation_model_path=Path('mt'))
    preview.PreviewRuntime(config)
    assert calls == [override or config.asr_model_path]
    assert config.asr_model_path == Path('multilingual-formal')


def test_preview_model_override_is_opt_in_and_accepts_operator_env(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH', raising=False)
    assert Settings(_env_file=None).preview_asr_model_path is None
    monkeypatch.setenv('LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH', 'english-preview')
    assert Settings(_env_file=None).preview_asr_model_path == Path('english-preview')


@pytest.mark.parametrize('candidate_state,expected', [
    ('missing', False), ('partial', False), ('complete', True), ('unset', True),
])
def test_ui_disables_incomplete_preview_candidate_without_disabling_formal_asr(
        tmp_path, monkeypatch, candidate_state, expected):
    from lecture_copilot.api import ui
    from lecture_copilot.config import settings
    from lecture_copilot.setup_checks import ASR_MODEL_FILES
    candidate = tmp_path / 'candidate'
    if candidate_state in ('partial', 'complete'):
        candidate.mkdir()
        for name in ASR_MODEL_FILES[:1] if candidate_state == 'partial' else ASR_MODEL_FILES:
            (candidate / name).write_bytes(b'presence fixture; no native model')
    monkeypatch.setattr(ui, 'asr_setup', lambda _: SimpleNamespace(available=True))
    monkeypatch.setattr(settings, 'enable_live_preview', True)
    monkeypatch.setattr(settings, 'enable_preview_busy_recovery', True)
    monkeypatch.setattr(settings, 'preview_asr_model_path', None if candidate_state == 'unset' else candidate)
    value = ui.workspace_config()
    assert value['asr_available'] is True
    assert value['preview_available'] is expected
    assert value['preview_delta_available'] is expected
    assert value['preview_busy_recovery_available'] is expected
    assert str(candidate) not in str(value)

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

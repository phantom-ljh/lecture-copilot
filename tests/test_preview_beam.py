from functools import partial
from types import SimpleNamespace

import pytest

from lecture_copilot.asr import warm_worker
from lecture_copilot.capture import preview
from lecture_copilot.config import Settings


@pytest.mark.parametrize('aligned', [False, True])
@pytest.mark.parametrize('zero', [False, True])
def test_balanced_preview_preserves_alignment_and_temperature(monkeypatch, aligned, zero):
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService',
                        lambda *args, **kw: calls.append(kw))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *args: None)
    value = preview.PreviewRuntime(SimpleNamespace(asr_model_path='asr', translation_model_path='translation',
        enable_preview_word_agreement=aligned, enable_preview_temperature_zero=zero, preview_beam_size=3))
    worker = calls[0]['worker_target']
    assert isinstance(worker, partial) and worker.func is warm_worker.serve_balanced_preview_worker
    assert worker.keywords == {'include_words': aligned, 'temperature_zero': zero}
    monkeypatch.setattr(warm_worker, 'serve_worker', lambda *args, **kw: calls.append(kw))
    worker('pipe', 'model')
    factory = calls[-1]['provider_factory']
    assert factory.keywords == {'beam_size': 3, 'include_words': aligned, 'temperature_zero': zero}
    assert value.beam_size == 3


def test_default_is_preview_only_and_operator_can_restore_beam5(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_PREVIEW_BEAM_SIZE', raising=False)
    assert Settings(_env_file=None).preview_beam_size == 3
    monkeypatch.setenv('LECTURE_COPILOT_PREVIEW_BEAM_SIZE', '5')
    assert Settings(_env_file=None).preview_beam_size == 5
    # Stable/native constructors still default to beam 5; adapter tests assert forwarding.
    import inspect
    assert inspect.signature(warm_worker.FasterWhisperProvider).parameters['beam_size'].default == 5


@pytest.mark.parametrize('value', [True, False, 1, 2, 4, 6, 3.0, '03', None])
def test_bad_operator_beam_rejected(value):
    with pytest.raises(ValueError):
        Settings(_env_file=None, preview_beam_size=value)


def test_metadata_survives_exact_cache_and_translation():
    from test_capture import wav
    from test_preview_asr_cache import runtime, transcribe
    value = runtime()
    value.beam_size = 3
    first = transcribe(value, wav(48000))
    second = transcribe(value, wav(48000))
    assert second.transcription_reused
    assert first.beam_size == second.beam_size == value.translate(second, True).beam_size == 3


@pytest.mark.parametrize('value', [True, 1, 4, '3', 3.0])
def test_response_rejects_unbounded_or_coerced_beam(value):
    from test_capture import wav
    from test_preview_asr_cache import runtime, transcribe
    result = transcribe(runtime(), wav(48000)).model_dump()
    result['beam_size'] = value
    with pytest.raises(ValueError):
        preview.PreviewResult.model_validate(result)

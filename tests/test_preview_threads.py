from functools import partial
from types import SimpleNamespace

import pytest

from lecture_copilot.asr import warm_worker
from lecture_copilot.capture import preview
from lecture_copilot.config import Settings


@pytest.mark.parametrize('beam', [3, 5])
@pytest.mark.parametrize('aligned', [False, True])
@pytest.mark.parametrize('zero', [False, True])
def test_threaded_worker_preserves_other_policies(monkeypatch, beam, aligned, zero):
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService', lambda *args, **kw: calls.append(kw))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *args: None)
    runtime = preview.PreviewRuntime(SimpleNamespace(asr_model_path='model', translation_model_path='mt',
        preview_cpu_threads=4, preview_beam_size=beam,
        enable_preview_word_agreement=aligned, enable_preview_temperature_zero=zero))
    worker = calls[0]['worker_target']
    assert isinstance(worker, partial) and worker.func is warm_worker.serve_threaded_preview_worker
    monkeypatch.setattr(warm_worker, 'serve_worker', lambda *args, **kw: calls.append(kw))
    worker('pipe', 'path')
    assert calls[-1]['provider_factory'].keywords == {'cpu_threads': 4, 'beam_size': beam,
        'include_words': aligned, 'temperature_zero': zero}
    assert runtime.cpu_threads == 4


@pytest.mark.parametrize('value', [True, False, 1, 3, 8, 4.0, '04', None])
def test_thread_setting_rejects_coercion_or_unbounded_values(value, tmp_path):
    with pytest.raises(ValueError):
        Settings(_env_file=None, preview_cpu_threads=value)
    with pytest.raises(ValueError):
        warm_worker.FasterWhisperProvider(tmp_path, cpu_threads=value)


def test_threads_default_conservative_and_explicit_env_supported(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_PREVIEW_CPU_THREADS', raising=False)
    assert Settings(_env_file=None).preview_cpu_threads == 2
    monkeypatch.setenv('LECTURE_COPILOT_PREVIEW_CPU_THREADS', '4')
    assert Settings(_env_file=None).preview_cpu_threads == 4


def test_thread_receipt_preserved_by_cache_and_translation():
    from test_capture import wav
    from test_preview_asr_cache import runtime, transcribe
    value = runtime()
    value.cpu_threads = 4
    first = transcribe(value, wav(48000))
    second = transcribe(value, wav(48000))
    assert second.transcription_reused
    assert first.cpu_threads == second.cpu_threads == value.translate(second, True).cpu_threads == 4


@pytest.mark.parametrize('threads', [2, 4])
def test_alignment_profile_preserves_cpu_and_search_options(monkeypatch, threads):
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService', lambda *args, **kw: calls.append(kw))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *args: None)
    preview.PreviewRuntime(SimpleNamespace(asr_model_path='asr', translation_model_path='mt',
        enable_preview_alignment_first=True, preview_cpu_threads=threads, preview_beam_size=5,
        enable_preview_word_agreement=False, enable_preview_temperature_zero=True))
    worker = calls[0]['worker_target']
    assert worker.func is warm_worker.serve_alignment_first_preview_worker
    monkeypatch.setattr(warm_worker, 'serve_worker', lambda *args, **kw: calls.append(kw))
    worker('pipe', 'model')
    assert calls[-1]['provider_factory'].keywords == {'preview_alignment_first': True,
        'cpu_threads': threads, 'beam_size': 5, 'include_words': False, 'temperature_zero': True}


@pytest.mark.parametrize('value', [1, 'true', None])
def test_alignment_switch_requires_native_boolean(tmp_path, value):
    with pytest.raises(ValueError, match='explicit boolean'):
        warm_worker.FasterWhisperProvider(tmp_path, preview_alignment_first=value)


def test_rolling_alignment_default_and_operator_rollback(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST', raising=False)
    assert Settings(_env_file=None).enable_preview_alignment_first is True
    monkeypatch.setenv('LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST', 'false')
    assert Settings(_env_file=None).enable_preview_alignment_first is False


@pytest.mark.parametrize('threads', [True, 3, 4.0, '4'])
def test_response_rejects_malformed_thread_receipt(threads):
    from test_capture import wav
    from test_preview_asr_cache import runtime, transcribe
    value = transcribe(runtime(), wav(48000)).model_dump()
    value['cpu_threads'] = threads
    with pytest.raises(ValueError):
        preview.PreviewResult.model_validate(value)

"""Decode policy wiring checks using native-interface fixtures, not accuracy evidence."""
import sys
from types import SimpleNamespace

import pytest
from test_capture import wav

from lecture_copilot.asr import warm_worker
from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.capture import preview


@pytest.mark.parametrize('threads', [2, 4])
@pytest.mark.parametrize('beam', [1, 3, 5])
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('retry', [False, True])
def test_temperature_policy_reaches_native_decode_and_alignment_retry(tmp_path, monkeypatch, enabled, retry, beam, threads):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'fixture')
    calls = []
    model_options = {}

    class Model:
        supported_languages = ('en',)

        def __init__(self, *args, **kwargs):
            model_options.update(kwargs)

        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            end = 5 if retry and len(calls) == 1 else 0.8
            return iter([SimpleNamespace(start=0.2, end=end, text=' Hello')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    audio = tmp_path / 'input.wav'
    audio.write_bytes(wav(48000))
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    result = FasterWhisperProvider(tmp_path, temperature_zero=enabled, beam_size=beam, cpu_threads=threads).transcribe(audio, source, 3, 'en')
    assert result.raw_text == ' Hello' and result.corrected_text is None
    assert model_options['cpu_threads'] == threads and model_options['num_workers'] == 1
    assert len(calls) == 1 + retry
    for call in calls:
        assert (call.get('temperature') == (0.0,)) if enabled else 'temperature' not in call
        assert call['beam_size'] == beam and call['vad_filter'] is True
        assert call['condition_on_previous_text'] is False
    if retry:
        assert calls[1]['word_timestamps'] is True and result.timestamp_recovery is not None


@pytest.mark.parametrize('value', [0, 1, 'true', None])
def test_temperature_setting_requires_explicit_boolean(tmp_path, value):
    with pytest.raises(ValueError, match='explicit boolean'):
        FasterWhisperProvider(tmp_path, temperature_zero=value)


@pytest.mark.parametrize('aligned', [False, True])
@pytest.mark.parametrize('fast', [False, True])
def test_preview_selects_isolated_worker_without_changing_stable_defaults(monkeypatch, aligned, fast):
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService',
                        lambda *args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *args: None)
    runtime = preview.PreviewRuntime(SimpleNamespace(asr_model_path='asr', translation_model_path='translation',
        enable_preview_word_agreement=aligned, enable_preview_temperature_zero=fast))
    expected = (warm_worker.serve_fast_aligned_preview_worker if aligned else
                warm_worker.serve_fast_preview_worker) if fast else (
                warm_worker.serve_aligned_preview_worker if aligned else None)
    assert calls == ([{'worker_target': expected}] if expected else [{}])
    assert runtime.temperature_zero is fast


@pytest.mark.parametrize('aligned', [False, True])
def test_fast_worker_factory_combines_options(monkeypatch, aligned):
    calls = []
    monkeypatch.setattr(warm_worker, 'serve_worker', lambda *args, **kwargs: calls.append(kwargs))
    worker = warm_worker.serve_fast_aligned_preview_worker if aligned else warm_worker.serve_fast_preview_worker
    worker('pipe', 'model')
    factory = calls[0]['provider_factory']
    assert factory.func is FasterWhisperProvider
    assert factory.keywords == dict(temperature_zero=True, **({'include_words': True} if aligned else {}))


def test_policy_survives_translation_and_exact_asr_cache():
    from test_preview_asr_cache import runtime, transcribe
    value = runtime()
    value.temperature_zero = True
    first = transcribe(value, wav(48000))
    second = transcribe(value, wav(48000))
    assert second.transcription_reused
    assert first.decoding_policy == second.decoding_policy == 'temperature_zero'
    assert value.translate(second, True).decoding_policy == 'temperature_zero'


@pytest.mark.parametrize('beam', [True, False, 0, 2, 4, 6, '3', None])
def test_native_beam_width_is_explicit_bounded_integer(tmp_path, beam):
    with pytest.raises(ValueError, match='beam_size'):
        FasterWhisperProvider(tmp_path, beam_size=beam)

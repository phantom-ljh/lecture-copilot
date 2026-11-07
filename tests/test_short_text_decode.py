import sys
from types import SimpleNamespace

import pytest
from test_capture import wav

from lecture_copilot.asr import warm_worker
from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.models import ASRDecodeTiming, TranscriptionResult
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.capture import preview
from lecture_copilot.config import Settings


@pytest.mark.parametrize('enabled,language,duration,expected', [
    (False, 'en', 3, False), (True, 'en', 3, True), (True, 'en', 15, True),
    (True, 'en', 16, False), (True, 'auto', 3, False), (True, 'fr', 3, False),
])
def test_text_decoding_is_explicit_short_english_and_records_native_mode(
        tmp_path, monkeypatch, enabled, language, duration, expected):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'fixture')
    calls = []

    class Model:
        supported_languages = ('en', 'fr')

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **options):
            calls.append(options)
            return iter([SimpleNamespace(start=0, end=duration, text=' speech')]), SimpleNamespace(
                language='en' if language == 'auto' else language)

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    path = tmp_path / 'test.wav'; path.write_bytes(wav(duration * 16000))
    source, _ = inspect_audio(path.name, path.read_bytes())
    measured = FasterWhisperProvider(tmp_path, short_text_decode=enabled).transcribe(
        path, source, duration, language)
    assert calls[0].get('without_timestamps', False) is expected
    assert measured.decode_timing.text_token_decode is expected
    assert measured.words is None and measured.corrected_text is None


@pytest.mark.parametrize('value', [None, 0, 1, 'true'])
def test_text_decode_flag_is_strict(tmp_path, value):
    with pytest.raises(ValueError, match='explicit boolean'):
        FasterWhisperProvider(tmp_path, short_text_decode=value)


@pytest.mark.parametrize('words', [False, True])
def test_text_mode_retains_explicit_word_alignment_without_rolling_heuristic(words):
    provider = object.__new__(FasterWhisperProvider)
    provider.short_text_decode = True
    provider.include_words = words
    provider.short_first_alignment = False
    provider.preview_alignment_first = True
    assert provider._first_alignment(9, 'en', 48000) is words
    assert provider._first_alignment(9, 'fr', 48000) is True


@pytest.mark.parametrize('words', [False, True])
def test_preview_worker_preserves_selected_settings(monkeypatch, words):
    calls = []
    monkeypatch.setattr(warm_worker, 'serve_worker', lambda c, p, provider_factory: calls.append(provider_factory))
    warm_worker.serve_text_preview_worker(None, 'model', beam_size=5, cpu_threads=4,
        include_words=words, temperature_zero=True, alignment_first=False)
    factory = calls[0]
    assert factory.func is FasterWhisperProvider
    assert factory.keywords == {'short_text_decode': True, 'preview_alignment_first': False,
        'beam_size': 5, 'cpu_threads': 4, 'include_words': words, 'temperature_zero': True}


def test_operator_flag_only_changes_preview_factory(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE', raising=False)
    assert Settings(_env_file=None).enable_preview_text_decode is False
    monkeypatch.setenv('LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE', 'true')
    settings = Settings(_env_file=None)
    calls = []
    monkeypatch.setattr(preview, 'WarmTranscriptionService', lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(preview, 'WarmTranslationService', lambda *a: None)
    preview.PreviewRuntime(settings)
    assert calls[0]['worker_target'].func is warm_worker.serve_text_preview_worker


@pytest.mark.parametrize('language,duration', [('fr', 3), ('en', 16)])
def test_text_mode_receipt_rejects_unbound_language_and_duration(language, duration):
    from test_asr_decode_timing import result
    value = result().model_dump()
    value.update(language=language, duration_seconds=duration,
                 decode_timing=ASRDecodeTiming(first_pass_seconds=1, text_token_decode=True))
    with pytest.raises(ValueError, match='short English'):
        TranscriptionResult.model_validate(value)


@pytest.mark.parametrize('requested,reported', [(True, False), (True, None), (False, True), (True, True)])
def test_preview_requires_native_evidence_for_selected_mode(requested, reported):
    from test_capture_transcripts import FakeASR
    from test_preview_asr_cache import runtime, transcribe

    class Service(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            if reported is not None:
                result.decode_timing = ASRDecodeTiming(first_pass_seconds=0,
                                                      text_token_decode=reported)
            return result

    value = runtime(); value.asr = Service(); value.text_decode = requested
    if requested == reported:
        assert transcribe(value, wav(48000)).transcription.decode_timing.text_token_decode
    else:
        with pytest.raises(ValueError, match='policy mismatch'):
            transcribe(value, wav(48000))
        assert getattr(value, '_asr_cache', None) is None

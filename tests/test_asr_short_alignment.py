import sys
import wave
from types import SimpleNamespace

import pytest

from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.provider import FasterWhisperProvider


@pytest.mark.parametrize('enabled,duration,passes', [
    (False, 15, 2), (True, 15, 1), (True, 30, 1), (True, 31, 2),
])
def test_short_alignment_is_explicit_bounded_and_retains_decoding_settings(
        enabled, duration, passes, tmp_path, monkeypatch):
    calls = []
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'test')

    class Model:
        supported_languages = ('en',)

        def __init__(self, *args, **kwargs):
            assert kwargs['compute_type'] == 'int8' and kwargs['cpu_threads'] == 2

        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            end = duration - 1 if kwargs.get('word_timestamps') else duration + 2
            return iter([SimpleNamespace(start=0, end=end, text=' raw original')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    audio = tmp_path / 'test.wav'
    with wave.open(str(audio), 'wb') as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
        out.writeframes(b'\0\0' * (duration * 16000))
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    provider = FasterWhisperProvider(tmp_path, short_first_alignment=enabled)
    assert provider.cpu_threads == 2
    result = provider.transcribe(
        audio, source, duration, 'en')
    assert len(calls) == passes
    assert all(c['beam_size'] == 5 and c['vad_filter'] and not c['condition_on_previous_text'] for c in calls)
    assert result.raw_text == ' raw original' and result.corrected_text is None
    assert result.decode_timing.first_pass_word_alignment == (enabled and duration <= 30)
    assert (result.timestamp_recovery is not None) == (passes == 2)


def test_already_aligned_overrun_is_rejected_without_clamping_or_repeating(tmp_path, monkeypatch):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'test')
    calls = []

    class Model:
        supported_languages = ('en',)

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            return iter([SimpleNamespace(start=0, end=20, text=' original')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    audio = tmp_path / 'test.wav'
    with wave.open(str(audio), 'wb') as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
        out.writeframes(b'\0\0' * 240000)
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    with pytest.raises(ValueError, match='exceeds audio duration'):
        FasterWhisperProvider(tmp_path, short_first_alignment=True).transcribe(audio, source, 15, 'en')
    assert len(calls) == 1 and calls[0]['word_timestamps']


@pytest.mark.parametrize('flag', [None, 1, 'true'])
def test_strategy_requires_explicit_boolean(tmp_path, flag):
    with pytest.raises(ValueError, match='explicit boolean'):
        FasterWhisperProvider(tmp_path, short_first_alignment=flag)


@pytest.mark.parametrize('duration,context_start,expected_first', [
    (3, None, False), (6, None, False), (9, None, False), (9, 48000, True), (15, None, False)])
def test_preview_first_alignment_is_only_nine_seconds(tmp_path, monkeypatch, duration, context_start, expected_first):
    from test_capture import wav
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path/name).write_bytes(b'fixture')
    calls = []

    class Model:
        supported_languages = ('en',)

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            end = duration - 0.2 if kwargs.get('word_timestamps') else duration + 2
            return iter([SimpleNamespace(start=0, end=end, text=' raw')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    audio = tmp_path/'preview.wav'
    audio.write_bytes(wav(duration*16000))
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    result = FasterWhisperProvider(tmp_path, preview_alignment_first=True).transcribe(audio, source, duration, 'en', preview_start_sample=context_start)
    assert result.raw_text == ' raw' and result.corrected_text is None
    assert result.decode_timing.first_pass_word_alignment is expected_first
    assert len(calls) == (1 if expected_first else 2)
    assert (result.timestamp_recovery is None) is expected_first

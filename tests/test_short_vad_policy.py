import sys
from types import SimpleNamespace

import pytest
from test_capture import wav

from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.asr.provider import FasterWhisperProvider
from tools import benchmark_short_text_decode as benchmark


@pytest.mark.parametrize('language,duration,active', [
    ('en', 15, True), ('en', 16, False), ('fr', 3, False), ('auto', 3, False),
])
def test_quiet_policy_scope_native_receipt_and_retry_are_consistent(
        tmp_path, monkeypatch, language, duration, active):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'fixture')
    calls = []

    class Model:
        supported_languages = ('en', 'fr')

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **options):
            calls.append(options)
            end = duration if options.get('word_timestamps') else duration + 2
            return iter([SimpleNamespace(start=0, end=end, text=' raw speech')]), SimpleNamespace(
                language='en' if language == 'auto' else language, duration_after_vad=duration - 0.5)

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    path = tmp_path / 'input.wav'; path.write_bytes(wav(duration * 16000))
    source, _ = inspect_audio(path.name, path.read_bytes())
    provider = FasterWhisperProvider(tmp_path, short_text_decode=True, short_vad_policy='retain_quiet')
    result = provider.transcribe(path, source, duration, language)
    assert len(calls) == 2
    assert all(c.get('vad_parameters') == ({'threshold': .35} if active else None) for c in calls)
    assert all(c['vad_filter'] is True for c in calls)
    assert result.decode_timing.vad_policy == ('retain_quiet' if active else 'native')
    assert result.decode_timing.vad_retained_seconds == duration - .5
    assert result.timestamp_recovery is not None and result.raw_text == ' raw speech'


@pytest.mark.parametrize('policy', [None, 0, 'aggressive', {'threshold': .35}])
def test_unknown_vad_policy_rejected_before_model_load(tmp_path, policy):
    with pytest.raises(ValueError, match='unsupported short VAD'):
        FasterWhisperProvider(tmp_path, short_vad_policy=policy)


def test_vad_exploration_requires_explicit_text_decoding(tmp_path):
    with pytest.raises(ValueError, match='requires text decoding'):
        FasterWhisperProvider(tmp_path, short_vad_policy='retain_quiet')


@pytest.mark.parametrize('fields', [
    {'vad_retained_seconds': 16}, {'vad_retained_seconds': -1},
    {'vad_retained_seconds': float('nan')}, {'vad_policy': 'retain_quiet'},
])
def test_invalid_or_unbound_vad_diagnostics_rejected(fields):
    from test_asr_decode_timing import result
    value = result().model_dump()
    value['decode_timing'] = {'first_pass_seconds': 1, **fields}
    with pytest.raises(ValueError):
        TranscriptionResult.model_validate(value)


def test_vad_benchmark_keeps_text_decode_and_beam_unchanged(monkeypatch):
    calls = []
    monkeypatch.setattr(benchmark, 'serve_worker', lambda c, p, factory: calls.append(factory))
    benchmark.policy_worker(None, 'model', text_only=True, beam=3, vad_policy='retain_quiet')
    assert calls[0].keywords == {'short_text_decode': True, 'beam_size': 3, 'short_vad_policy': 'retain_quiet'}


def test_preview_rejects_unselected_experimental_vad_before_cache_or_display():
    from test_capture_transcripts import FakeASR
    from test_preview_asr_cache import runtime, transcribe

    from lecture_copilot.asr.models import ASRDecodeTiming

    class Service(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            result.decode_timing = ASRDecodeTiming(first_pass_seconds=0,
                text_token_decode=True, vad_policy='retain_quiet')
            return result

    value = runtime(); value.text_decode = True; value.asr = Service()
    with pytest.raises(ValueError, match='unselected experimental'):
        transcribe(value, wav(48000))
    assert getattr(value, '_asr_cache', None) is None

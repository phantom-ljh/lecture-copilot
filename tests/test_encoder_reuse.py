"""Acoustic-state isolation and invalidation, independent of native model weights."""
import asyncio

import numpy as np
import pytest

from lecture_copilot.asr.encoder_reuse import (
    RetryEncoderMixin, begin_alignment_retry, encoder_scope,
)
from lecture_copilot.asr.provider import FasterWhisperProvider


class Native:
    def __init__(self):
        self.calls = 0

    def encode(self, features):
        self.calls += 1
        return object()


class Model(RetryEncoderMixin, Native):
    pass


def test_reuse_only_identical_features_after_retry_and_clear_on_exit():
    model = Model()
    features = np.zeros((80, 3000), dtype=np.float32)
    with encoder_scope(model, enabled=True) as state:
        first = model.encode(features)
        assert model.encode(features) is not first  # No cache hits in normal decoding.
        last = state.output
        begin_alignment_retry(model)
        assert model.encode(features.copy()) is last
        features[0, 0] = 1
        changed = model.encode(features)
        assert changed is not last and model.calls == 3
        assert model.encode(features.copy()) is changed and state.hits == 2
    assert state.features is state.output is None
    with encoder_scope(model, enabled=True):
        begin_alignment_retry(model)
        assert model.encode(features) is not changed


@pytest.mark.parametrize('features', [
    np.zeros((80, 3001), dtype=np.float32), np.zeros((80, 10), dtype=np.float64),
    np.zeros((1, 80, 10), dtype=np.float32), np.zeros((79, 10), dtype=np.float32),
])
def test_unsupported_feature_layout_bypasses_cache(features):
    model = Model()
    with encoder_scope(model, enabled=True) as state:
        model.encode(features)
        begin_alignment_retry(model)
        model.encode(features)
        assert model.calls == 2 and state.features is None


def test_failure_drops_state_and_nested_model_cannot_read_another_model():
    first, second = Model(), Model()
    features = np.zeros((80, 3), dtype=np.float32)
    with pytest.raises(RuntimeError):
        with encoder_scope(first, enabled=True) as state:
            expected = first.encode(features)
            begin_alignment_retry(first)
            assert second.encode(features) is not expected
            with encoder_scope(first, enabled=False):
                assert first.encode(features) is not expected
            assert first.encode(features) is expected
            raise RuntimeError('fixture')
    assert state.features is state.output is None
    assert first.encode(features) is not expected


def test_concurrent_tasks_with_same_model_have_separate_state():
    model = Model()
    features = np.zeros((80, 3), dtype=np.float32)

    async def task():
        with encoder_scope(model, enabled=True):
            output = model.encode(features)
            await asyncio.sleep(0)
            begin_alignment_retry(model)
            assert model.encode(features) is output
            return output

    async def run():
        return await asyncio.gather(task(), task())

    first, second = asyncio.run(run())
    assert first is not second and model.calls == 2


@pytest.mark.parametrize('value', [None, 0, 1, 'true'])
def test_provider_requires_explicit_reuse_flag(tmp_path, value):
    with pytest.raises(ValueError, match='explicit boolean'):
        FasterWhisperProvider(tmp_path, reuse_retry_encoder=value)


@pytest.mark.parametrize('enabled,duration,expected_encodes', [
    (True, 15, 1), (False, 15, 2), (True, 31, 2),
])
def test_provider_reuses_encoder_for_retry_only_within_one_short_request(
        tmp_path, monkeypatch, enabled, duration, expected_encodes):
    import sys
    import wave
    from types import SimpleNamespace
    from lecture_copilot.asr.audio import inspect_audio

    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'fixture')

    class NativeModel(Native):
        supported_languages = ('en',)

        def __init__(self, *args, **kwargs):
            super().__init__()

        def transcribe(self, samples, **options):
            self.encode(np.ones((80, 3000), dtype=np.float32))
            end = duration - 1 if options.get('word_timestamps') else duration + 2
            return iter([SimpleNamespace(start=0, end=end, text=' speech')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=NativeModel))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    path = tmp_path / 'test.wav'
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
        out.writeframes(b'\0\0' * 16000 * duration)
    source, _ = inspect_audio(path.name, path.read_bytes())
    provider = FasterWhisperProvider(tmp_path, reuse_retry_encoder=enabled)
    first = provider.transcribe(path, source, duration, 'en')
    second = provider.transcribe(path, source, duration, 'en')
    assert provider.model.calls == 2 * expected_encodes
    assert first.raw_text == second.raw_text == ' speech'
    assert first.timestamp_recovery is not None and second.timestamp_recovery is not None

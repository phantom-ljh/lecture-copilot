"""Fail closed on the measured hint regression without losing audio or workers."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_asr_hints import recipe
from test_capture_transcripts import closed_capture, repository  # noqa: F401
from test_transcription import wav_bytes
from test_warm_transcription import CountingProvider

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.hint_policy import (
    FAST_PREVIEW_WEIGHTS,
    UNSUPPORTED_HINT_MESSAGE,
    ASRHintsUnsupported,
    validate_hint_profile,
)
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.main import app


@pytest.mark.parametrize('duration', [0.1, 9, 15])
def test_known_weights_reject_at_short_audio_boundary(duration):
    with pytest.raises(ASRHintsUnsupported, match='Turn off course hints'):
        validate_hint_profile(FAST_PREVIEW_WEIGHTS, True, duration)


@pytest.mark.parametrize('sha,temperature,duration', [
    ('a' * 64, True, 9), (FAST_PREVIEW_WEIGHTS, False, 9),
    (FAST_PREVIEW_WEIGHTS, True, 15.001),
])
def test_other_profiles_are_not_silently_reconfigured(sha, temperature, duration):
    validate_hint_profile(sha, temperature, duration)


@pytest.mark.parametrize('text_mode', [False, True])
def test_provider_rejects_before_tokenizer_audio_or_inference(tmp_path, text_mode):
    provider = object.__new__(FasterWhisperProvider)
    provider.model = SimpleNamespace(supported_languages=['en'])
    provider.model_sha256 = FAST_PREVIEW_WEIGHTS
    provider.temperature_zero = True
    provider.short_text_decode = text_mode
    provider.short_vad_policy = 'native'
    source, _ = inspect_audio('audio.wav', wav_bytes())
    # Missing tokenizer and missing file prove no native or acoustic work occurs.
    with pytest.raises(ASRHintsUnsupported):
        provider._transcribe(tmp_path / 'missing.wav', source, 9, 'en', decoding_hints=recipe())


@pytest.mark.parametrize('hinted,temperature,known_weights', [
    (False, True, True), (True, False, True), (True, True, False),
])
def test_supported_calls_preserve_native_options_and_raw_recipe(
        tmp_path, monkeypatch, hinted, temperature, known_weights):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'fixture')
    calls = []

    class Model:
        supported_languages = ('en',)
        max_length = 448
        hf_tokenizer = SimpleNamespace(encode=lambda *a, **k: SimpleNamespace(ids=[1]))

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **options):
            calls.append(options)
            return iter([SimpleNamespace(start=0, end=.1, text=' original')]), SimpleNamespace(language='en')

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr('lecture_copilot.asr.provider.version', lambda _: 'fixture')
    provider = FasterWhisperProvider(tmp_path, temperature_zero=temperature, short_text_decode=True)
    provider.model_sha256 = FAST_PREVIEW_WEIGHTS if known_weights else 'a' * 64
    audio = tmp_path / 'audio.wav'
    audio.write_bytes(wav_bytes())
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    hints = recipe() if hinted else None
    result = provider.transcribe(audio, source, .25, 'en', decoding_hints=hints)
    expected = {'language': 'en', 'beam_size': 5, 'vad_filter': True,
                'condition_on_previous_text': False, 'without_timestamps': True}
    if temperature:
        expected['temperature'] = (0.0,)
    if hinted:
        expected['hotwords'] = hints.prompt
    assert calls == [expected]
    assert result.decoding_hints == hints
    assert result.source == source and result.raw_text == ' original'
    assert result.corrected_text is None


class RejectingHintProvider(CountingProvider):
    def transcribe(self, *args, decoding_hints=None):
        if decoding_hints is not None:
            raise ASRHintsUnsupported('private model path and prompt')
        return super().transcribe(*args)


def rejecting_hint_worker(connection, model_path):
    serve_worker(connection, model_path, RejectingHintProvider)


def test_real_spawned_worker_redacts_rejection_and_reuses_same_process(tmp_path):
    service = WarmTranscriptionService(tmp_path, 20, worker_target=rejecting_hint_worker)
    try:
        with pytest.raises(ASRHintsUnsupported) as caught:
            service.transcribe('audio.wav', wav_bytes(), 'en', decoding_hints=recipe())
        assert str(caught.value) == UNSUPPORTED_HINT_MESSAGE
        process = service._process
        pid = process.pid
        assert process.is_alive()
        result = service.transcribe('audio.wav', wav_bytes(), 'en')
        assert service._process is process and process.pid == pid
        assert (tmp_path / 'loads').read_text().splitlines() == ['loaded']
        assert result.decoding_hints is None and result.corrected_text is None
        assert result.raw_text == ' audio.wav'
        assert not any(Path(p).exists()
                       for p in (tmp_path / 'jobs').read_text().splitlines())
    finally:
        service.close()


def test_one_shot_receipt_returns_typed_redacted_error(tmp_path):
    (tmp_path / 'result.json').write_text(json.dumps({'error': 'unsupported_hints', 'detail': 'private'}))
    with pytest.raises(ASRHintsUnsupported) as caught:
        IsolatedTranscriptionService._read_result(tmp_path, None, 9)
    assert str(caught.value) == UNSUPPORTED_HINT_MESSAGE


def test_capture_http_error_preserves_bound_recipe_and_saved_audio(repository):  # noqa: F811
    capture = closed_capture(repository)
    hints = recipe()
    repository.bind_decoding(capture.capture_id, hints)
    original = repository.audio(capture.capture_id, 0)

    class RejectingService:
        def transcribe(self, *args, **kwargs):
            assert kwargs['decoding_hints'] == hints
            raise ASRHintsUnsupported('private details')

    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_transcription_service] = lambda: RejectingService()
    try:
        with TestClient(app) as client:
            response = client.post(f'/api/v1/captures/{capture.capture_id}/chunks/0/transcript',
                                   json={'language': 'en'})
        assert response.status_code == 422
        assert response.json() == {'detail': UNSUPPORTED_HINT_MESSAGE}
        assert repository.audio(capture.capture_id, 0) == original
        assert repository.transcript(capture.capture_id, 0, 'en') is None
        assert repository.load(capture.capture_id).decoding_hints == hints
    finally:
        app.dependency_overrides.clear()

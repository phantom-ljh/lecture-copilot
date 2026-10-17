import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.asr.audio import ASRFailed
from lecture_copilot.capture.preview import PreviewBusy, PreviewRuntime
from lecture_copilot.config import Settings, settings
from lecture_copilot.main import app


@pytest.mark.parametrize('fields', [
    {}, {'enable_live_preview': True},
    {'enable_live_preview': True, 'asr_model_path': 'asr'},
    {'asr_model_path': 'asr', 'translation_model_path': 'mt'},
])
def test_warmup_needs_explicit_preview_and_both_server_models(fields):
    with pytest.raises(ValueError, match='warmup requires'):
        Settings(_env_file=None, enable_preview_startup_warmup=True, **fields)


def test_startup_warmup_defaults_off_and_accepts_preview_model_override(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_ENABLE_PREVIEW_STARTUP_WARMUP', raising=False)
    assert Settings(_env_file=None).enable_preview_startup_warmup is False
    monkeypatch.setenv('LECTURE_COPILOT_ENABLE_PREVIEW_STARTUP_WARMUP', 'true')
    value = Settings(_env_file=None, enable_live_preview=True,
                     preview_asr_model_path='preview', translation_model_path='mt')
    assert value.enable_preview_startup_warmup and value.asr_model_path is None


@pytest.mark.parametrize('speech', ['', ' invented speech'])
def test_warmup_uses_silence_without_touching_caption_caches_or_session_state(speech):
    import io
    import wave
    events = []

    def transcribe(filename, content, language):
        events.append('asr')
        assert filename == 'startup-silence.wav' and language == 'en'
        with wave.open(io.BytesIO(content), 'rb') as source:
            assert (source.getnchannels(), source.getsampwidth(), source.getframerate(),
                    source.getnframes()) == (1, 2, 16000, 48000)
            assert source.readframes(48000) == b'\0\0' * 48000
        return SimpleNamespace(raw_text=speech)

    value = object.__new__(PreviewRuntime)
    value._slot = threading.BoundedSemaphore(1)
    value.asr = SimpleNamespace(transcribe=transcribe)
    value.translator = SimpleNamespace(translate=lambda text: events.append(('mt', text)))
    preserved = {key: object() for key in ('_asr_cache', '_translation_cache',
                                         '_agreement_input', 'audio_buffer', 'agreement_tracker')}
    value.__dict__.update(preserved)
    if speech:
        with pytest.raises(ASRFailed, match='silence produced speech'):
            value.warmup()
        assert events == ['asr']
    else:
        value.warmup()
        assert events == ['asr', ('mt', 'Hello.')]
    assert all(getattr(value, key) is original for key, original in preserved.items())
    with value.admission():
        pass


def test_warmup_does_not_queue_behind_active_caption_request():
    value = object.__new__(PreviewRuntime); value._slot = threading.BoundedSemaphore(1)
    with value.admission():
        with pytest.raises(PreviewBusy):
            value.warmup()


def test_translation_warmup_failure_releases_admission():
    value = object.__new__(PreviewRuntime); value._slot = threading.BoundedSemaphore(1)
    value.asr = SimpleNamespace(transcribe=lambda *a: SimpleNamespace(raw_text=''))

    def fail(text):
        raise RuntimeError('fixture translation failure')

    value.translator = SimpleNamespace(translate=fail)
    with pytest.raises(RuntimeError, match='fixture translation failure'):
        value.warmup()
    with value.admission():
        pass


@pytest.mark.parametrize('enabled,fail', [(False, False), (True, False), (True, True)])
def test_lifespan_warms_before_readiness_and_closes_every_service_on_failure(
        monkeypatch, enabled, fail):
    events = []

    class Service:
        def __init__(self, label):
            self.label = label
        def close(self):
            events.append('close-' + self.label)

    class Preview(Service):
        def warmup(self):
            events.append('warmup')
            assert app.state.preview_runtime is self
            if fail:
                raise ASRFailed('fixture warmup failure')

    monkeypatch.setattr(settings, 'enable_live_preview', True)
    monkeypatch.setattr(settings, 'enable_preview_startup_warmup', enabled)
    monkeypatch.setattr(settings, 'asr_reuse_worker', True)
    monkeypatch.setattr(settings, 'translation_reuse_worker', True)
    monkeypatch.setattr('lecture_copilot.main.WarmTranscriptionService', lambda *a: Service('asr'))
    monkeypatch.setattr('lecture_copilot.main.WarmTranslationService', lambda *a: Service('mt'))
    monkeypatch.setattr('lecture_copilot.main.PreviewRuntime', lambda *a: Preview('preview'))
    if fail:
        with pytest.raises(ASRFailed, match='fixture warmup failure'):
            with TestClient(app):
                pytest.fail('startup must not reach readiness')
    else:
        with TestClient(app) as client:
            assert client.get('/api/v1/health').status_code == 200
            assert events == (['warmup'] if enabled else [])
    assert events == (['warmup'] if enabled else []) + ['close-preview', 'close-mt', 'close-asr']
    assert app.state.preview_runtime is app.state.translation_service is app.state.transcription_service is None

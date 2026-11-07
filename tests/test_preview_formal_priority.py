import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import test_provisional_preview as preview_fixtures
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api import preview as preview_api
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.capture.preview import PreviewBusy
from lecture_copilot.config import Settings, settings
from lecture_copilot.main import app

preview = preview_fixtures.preview


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('stage', ['asr', 'translation', 'capture'])
@pytest.mark.parametrize('priority', [False, True])
@pytest.mark.parametrize('budget', [0, 3])
def test_formal_work_skips_preview_then_recovers(preview, monkeypatch, stream, stage, priority, budget):
    client, runtime, _ = preview
    entered, release = threading.Event(), threading.Event()
    from lecture_copilot.capture.preview_priority import PreviewPriorityGate
    now = [0.0]
    monkeypatch.setattr(preview_api, 'priority_gate', PreviewPriorityGate(lambda: now[0]))
    monkeypatch.setattr(settings, 'preview_formal_wait_seconds', budget)
    prepared = []
    prepare = runtime.prepare_audio

    def prepare_audio(*args):
        prepared.append(True)
        return prepare(*args)

    monkeypatch.setattr(runtime, 'prepare_audio', prepare_audio)

    class ASR(FakeASR):
        def transcribe(self, *args):
            entered.set()
            assert release.wait(8)
            return super().transcribe(*args)

    class Translator(FakeTranslator):
        def translate(self, text):
            entered.set()
            assert release.wait(8)
            return super().translate(text)

    monkeypatch.setattr(settings, 'enable_preview_formal_priority', priority)
    monkeypatch.setitem(app.dependency_overrides, get_transcription_service, ASR)
    monkeypatch.setitem(app.dependency_overrides, get_translation_service, Translator)
    if stage == 'capture':
        from test_capture_transcripts import closed_capture

        from lecture_copilot.capture.repository import SQLiteCaptureRepository
        repository = SQLiteCaptureRepository(settings.session_database_path)
        capture = closed_capture(repository, 1)
        url = f'/api/v1/captures/{capture.capture_id}/chunks/0/transcript'
        send = lambda: client.post(url, json={'language': 'en'})
    elif stage == 'asr':
        send = lambda: client.post('/api/v1/audio/transcribe',
            files={'file': ('formal.wav', wav(48000), 'audio/wav')})
    else:
        send = lambda: client.post('/api/v1/translation/translate', json={'text': 'original'})
    path = f'/api/v1/audio/preview?stream={str(stream).lower()}&translate=true'
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(send)
        try:
            assert entered.wait(4)
            response = client.post(path, content=wav(48000), headers={'Content-Type': 'audio/wav'})
            assert response.status_code == (429 if priority else 200)
            assert response.headers.get('Retry-After') == ('1' if priority else None)
            assert len(runtime.asr.calls) == (0 if priority else 1)
            assert len(runtime.translator.calls) == (0 if priority else 1)
            assert len(prepared) == (0 if priority else 1)
            assert not future.done()
            if priority and budget:
                now[0] = 3.0
                assert client.post(path, content=wav(48000),
                    headers={'Content-Type': 'audio/wav'}).status_code == 200
                assert not future.done()
            # Busy admission leaves the preview slot available and does not queue work.
            with runtime.admission():
                pass
        finally:
            release.set()
        assert future.result(timeout=4).status_code == 200
    if stage == 'capture':
        assert client.get(url).json()['result']['raw_text'] == ' original text '
    assert client.post(path, content=wav(48000), headers={'Content-Type': 'audio/wav'}).status_code == 200


def test_queued_formal_request_also_blocks_preview(monkeypatch):
    monkeypatch.setattr(settings, 'enable_preview_formal_priority', True)
    monkeypatch.setattr(preview_api, 'transcription_limiter',
        SimpleNamespace(borrowed_tokens=0, statistics=lambda: SimpleNamespace(tasks_waiting=1)))
    with pytest.raises(PreviewBusy):
        preview_api.require_preview_capacity()


def test_formal_priority_default_and_rollback(monkeypatch):
    monkeypatch.delenv('LECTURE_COPILOT_ENABLE_PREVIEW_FORMAL_PRIORITY', raising=False)
    assert Settings(_env_file=None).enable_preview_formal_priority is True
    monkeypatch.setenv('LECTURE_COPILOT_ENABLE_PREVIEW_FORMAL_PRIORITY', 'false')
    assert Settings(_env_file=None).enable_preview_formal_priority is False

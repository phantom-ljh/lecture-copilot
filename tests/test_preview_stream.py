import asyncio
import json
import threading

import anyio
import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import PreviewStreamResponse, frame, get_preview_runtime
from lecture_copilot.capture.preview import PreviewBusy, PreviewRuntime
from lecture_copilot.config import settings
from lecture_copilot.main import app


def runtime():
    value = object.__new__(PreviewRuntime)
    value.asr, value.translator = FakeASR(), FakeTranslator()
    value._slot = threading.BoundedSemaphore(1)
    return value


@pytest.mark.parametrize('translate', [True, False])
def test_stream_frames_bound_to_same_audio_and_no_archive(monkeypatch, tmp_path, translate):
    value = runtime()
    monkeypatch.setitem(app.dependency_overrides, get_preview_runtime, lambda: value)
    monkeypatch.setattr(settings, 'session_database_path', tmp_path / 'archive.sqlite3')
    with TestClient(app) as client:
        response = client.post(f'/api/v1/audio/preview?stream=true&translate={str(translate).lower()}',
                               content=wav(48000), headers={'Content-Type': 'audio/wav'})
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/x-ndjson'
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-accel-buffering'] == 'no'
    parts = [json.loads(line) for line in response.text.splitlines()]
    assert [part['event'] for part in parts] == ['transcript', 'completed']
    initial, final = [part['value'] for part in parts]
    assert initial['translation_status'] == 'not_requested' and initial['translation'] is None
    assert final['translation_status'] == ('completed' if translate else 'not_requested')
    assert initial['transcription'] == final['transcription']
    assert not (tmp_path / 'archive.sqlite3').exists()
    with value.admission():
        pass


def test_stream_busy_and_invalid_audio_are_private_http_errors(monkeypatch):
    value = runtime()
    monkeypatch.setitem(app.dependency_overrides, get_preview_runtime, lambda: value)
    with TestClient(app) as client:
        with value.admission():
            response = client.post('/api/v1/audio/preview?stream=true', content=wav(48000),
                                   headers={'Content-Type': 'audio/wav'})
        assert response.status_code == 429
        response = client.post('/api/v1/audio/preview?stream=true', content=wav(80000),
                               headers={'Content-Type': 'audio/wav'})
        assert response.status_code == 422 and value.asr.calls == []
    with value.admission():
        pass


def test_disconnect_keeps_slot_until_worker_finishes_and_first_frame_is_early():
    value = runtime()
    initial = value.transcribe(wav(48000), 0)
    entered, release = threading.Event(), threading.Event()
    events = []

    class SlowTranslator(FakeTranslator):
        def translate(self, text):
            entered.set()
            assert release.wait(3)
            return super().translate(text)

    value.translator = SlowTranslator()

    async def run():
        admission = value.admission()
        admission.__enter__()
        disconnect = anyio.Event()

        async def stages():
            yield frame('transcript', initial)
            final = await anyio.to_thread.run_sync(lambda: value.translate(initial, True))
            yield frame('completed', final)

        async def send(message):
            if message['type'] == 'http.response.body' and message.get('body'):
                events.append(json.loads(message['body']))

        async def receive():
            await disconnect.wait()
            return {'type': 'http.disconnect'}

        async def interrupt():
            with anyio.fail_after(2):
                while not entered.is_set():
                    await anyio.sleep(0.005)
            assert [e['event'] for e in events] == ['transcript']
            disconnect.set()
            await anyio.sleep(0.01)
            with pytest.raises(PreviewBusy), value.admission():
                pass
            release.set()

        response = PreviewStreamResponse(stages(), admission)
        async with anyio.create_task_group() as group:
            group.start_soon(interrupt)
            await response({'type': 'http', 'asgi': {'spec_version': '2.3'}}, receive, send)
        with value.admission():
            pass

    try:
        asyncio.run(run())
    finally:
        release.set()


def test_stream_release_when_transport_fails_before_body():
    value = runtime()
    admission = value.admission()
    admission.__enter__()

    async def stages():
        yield 'unused\n'

    async def send(message):
        raise OSError('transport gone')

    async def receive():
        await anyio.sleep_forever()

    async def run():
        response = PreviewStreamResponse(stages(), admission)
        with pytest.raises(ClientDisconnect):
            await response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send)

    asyncio.run(run())
    with value.admission():
        pass


def test_exact_text_translation_cache_is_bounded_expires_and_returns_copies(monkeypatch):
    from lecture_copilot.capture import preview

    value = runtime()
    calls = []
    translator = value.translator

    class Counted:
        def translate(self, text):
            calls.append(text)
            return translator.translate(text)

    value.translator = Counted()
    clock = [100.0]
    monkeypatch.setattr(preview.time, 'monotonic', lambda: clock[0])
    initial = value.transcribe(wav(48000), 0)
    first = value.translate(initial, True)
    second = value.translate(initial, True)
    assert len(calls) == 1 and first.translation == second.translation
    assert first.translation is not second.translation
    first.translation.translated_text = 'mutated caller'
    assert value.translate(initial, True).translation.translated_text != 'mutated caller'
    clock[0] += preview.TRANSLATION_CACHE_SECONDS
    value.translate(initial, True)
    assert len(calls) == 2
    monkeypatch.setattr(preview, 'MAX_TRANSLATION_CACHE_BYTES', 1)
    value._translation_cache = None
    value.translate(initial, True)
    assert value._translation_cache is None
    value.translate(initial, True)
    assert len(calls) == 4


def test_translation_cache_never_reuses_a_different_raw_text():
    value = runtime()
    initial = value.transcribe(wav(48000), 0)
    value.translate(initial, True)
    changed = initial.model_copy(deep=True)
    changed.transcription.raw_text = 'Different source'
    changed.transcription.segments[0].text = 'Different source'
    final = value.translate(changed, True)
    assert final.translation.source_text == 'Different source'
    assert value._translation_cache[0] == 'Different source'

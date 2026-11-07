import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import get_preview_runtime
from lecture_copilot.capture.preview import MAX_PREVIEW_BYTES, PreviewRuntime
from lecture_copilot.config import settings
from lecture_copilot.main import app


@pytest.fixture
def preview(tmp_path, monkeypatch):
    runtime = object.__new__(PreviewRuntime)
    runtime.asr, runtime.translator = FakeASR(), FakeTranslator()
    runtime._slot = threading.BoundedSemaphore(1)
    monkeypatch.setitem(app.dependency_overrides, get_preview_runtime, lambda: runtime)
    monkeypatch.setattr(settings, 'session_database_path', tmp_path / 'archive.sqlite3')
    monkeypatch.setattr(settings, 'course_database_path', tmp_path / 'courses.sqlite3')
    with TestClient(app) as client:
        yield client, runtime, tmp_path


def post(client, count=48000, start=0, translate=True, content=None):
    return client.post(f'/api/v1/audio/preview?start_sample={start}&translate={str(translate).lower()}',
                       content=wav(count) if content is None else content, headers={'Content-Type':'audio/wav'})


@pytest.mark.parametrize('count,start', [(48000,0),(96000,0),(144000,48000)])
def test_preview_source_bound_translation_never_creates_archive(preview, count, start):
    client, runtime, directory = preview
    response = post(client, count, start)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    value = response.json()
    assert value['scope'] == 'provisional-caption-v1' and value['stable'] is False
    assert value['sample_count'] == count and value['start_sample'] == start
    assert value['transcription']['source']['sha256'] == hashlib.sha256(wav(count)).hexdigest()
    assert value['translation']['source_text'] == value['transcription']['raw_text']
    assert value['translation_status'] == 'completed'
    assert value['translation']['numeric_review'] is not None
    assert not (directory / 'archive.sqlite3').exists() and not (directory / 'courses.sqlite3').exists()
    assert len(runtime.asr.calls) == 1


@pytest.mark.parametrize('count,start', [(1,0),(47999,0),(80000,0),(144001,0),(144000,115152000)])
def test_unsupported_or_out_of_range_windows_rejected_before_model(preview, count, start):
    client, runtime, _ = preview
    response = post(client, count, start)
    assert response.status_code in (413,422)
    assert runtime.asr.calls == []


def test_preview_disabled_by_default_and_bad_type_budget(preview):
    client, runtime, _ = preview
    assert not client.get('/ui/config').json()['preview_available']
    assert client.post('/api/v1/audio/preview', content=b'PRIVATE').status_code == 415
    assert post(client, content=b'x'*(MAX_PREVIEW_BYTES+1)).status_code == 413
    assert runtime.asr.calls == []


def test_no_translation_and_failure_keep_provisional_english(preview):
    client, runtime, _ = preview
    assert post(client, translate=False).json()['translation_status'] == 'not_requested'
    class Failing:
        def translate(self, text):
            raise RuntimeError('PRIVATE model diagnostics')
    runtime.translator = Failing()
    response = post(client)
    assert response.status_code == 200
    assert response.json()['translation_status'] == 'failed'
    assert response.json()['translation'] is None
    assert 'PRIVATE' not in response.text


@pytest.mark.parametrize('damage', ['audio_sha','translation_source','correction'])
def test_mutated_preview_evidence_rejected(preview, damage):
    client, runtime, _ = preview
    if damage == 'translation_source':
        class Wrong(FakeTranslator):
            def translate(self, text):
                return super().translate(text).model_copy(update={'source_text':'PRIVATE wrong source'})
        runtime.translator = Wrong()
    else:
        class WrongASR(FakeASR):
            def transcribe(self, *args):
                result = super().transcribe(*args)
                if damage == 'audio_sha':
                    result.source = result.source.model_copy(update={'sha256':'f'*64})
                else:
                    result.corrected_text = 'PRIVATE invented correction'
                return result
        runtime.asr = WrongASR()
    response = post(client)
    assert response.status_code == 422
    assert 'PRIVATE' not in response.text


def test_busy_preview_rejected_without_second_model_call(preview):
    client, runtime, _ = preview
    entered, release = threading.Event(), threading.Event()
    class Blocking(FakeASR):
        def transcribe(self, *args):
            entered.set(); assert release.wait(4)
            return super().transcribe(*args)
    runtime.asr = Blocking()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(post, client)
        try:
            assert entered.wait(2)
            assert post(client).status_code == 429
            assert client.get('/ui/config').status_code == 200
        finally:
            release.set()
        assert future.result(timeout=3).status_code == 200
    assert len(runtime.asr.calls) == 1
    assert post(client).status_code == 200


def test_preview_cleanup_closes_asr_even_if_translation_close_fails():
    runtime = object.__new__(PreviewRuntime)
    calls=[]
    class Closing:
        def __init__(self, name): self.name=name
        def close(self):
            calls.append(self.name)
            if self.name=='translation': raise RuntimeError('close')
    runtime.asr, runtime.translator = Closing('asr'), Closing('translation')
    with pytest.raises(RuntimeError): runtime.close()
    assert calls == ['translation','asr']

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.notes import get_notes_service
from lecture_copilot.capture import exporting, notes_store
from lecture_copilot.capture.notes import NotesFailed, extract_chunk, notes_request
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.main import app
from lecture_copilot.notes.service import ExtractiveNotesService
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'sessions.db')


def prepared(repository, sequence=0):
    capture = closed_capture(repository, 3)
    raw = transcribe_chunk(repository, FakeASR(), capture.capture_id, sequence, 'en')
    return capture, raw


class Counting(ExtractiveNotesService):
    def __init__(self):
        self.calls = 0

    def extract(self, request):
        self.calls += 1
        return super().extract(request)


def test_restart_resume_and_source_isolation(repository):
    capture, raw = prepared(repository)
    service = Counting()
    first = extract_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    restarted = SQLiteCaptureRepository(repository.path)
    assert extract_chunk(restarted, service, capture.capture_id, 0, 'en', raw.result_sha256) == first
    assert service.calls == 1
    assert first.result.highlights[0].text == raw.result.segments[0].text
    assert restarted.notes(capture.capture_id, 0, 'auto') is None
    assert repository.transcript(capture.capture_id, 0, 'en') == raw
    assert [e.state for e in restarted.notes_index(capture.capture_id, 'en').entries] == [
        'completed', 'missing_transcript', 'missing_transcript']
    with pytest.raises(SessionConflict):
        extract_chunk(repository, service, capture.capture_id, 0, 'en', 'f' * 64)
    assert service.calls == 1


@pytest.mark.parametrize('text', ['', '\u0085\n', '中文原句'])
def test_empty_and_chinese_sources_are_processed_explicitly(repository, text):
    capture = closed_capture(repository, 1)
    result = FakeASR().transcribe(f'classroom-{capture.capture_id}-000.wav',
                                 repository.audio(capture.capture_id, 0), 'zh')
    result.raw_text = text
    result.segments = [] if not text else [result.segments[0].model_copy(update={'text': text})]
    raw = repository.save_transcript(capture.capture_id, 0, 'zh', result)
    notes = extract_chunk(repository, Counting(), capture.capture_id, 0, 'zh', raw.result_sha256)
    assert bool(notes.result.highlights) == bool(text.strip())
    assert ('no_speech' in notes.result.warnings) == (not text.strip())
    assert repository.notes_index(capture.capture_id, 'zh').entries[0].state == 'completed'


@pytest.mark.parametrize('field,value', [
    ('data', b'broken'), ('data', 'wrong storage type'),
    ('data', b'x' * (512 * 1024 + 1)), ('source_sha256', 'f' * 64),
    ('result_sha256', 'f' * 64)])
def test_corruption_fails_closed(repository, field, value):
    capture, raw = prepared(repository)
    service = Counting()
    extract_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    with sqlite3.connect(repository.path) as connection:
        connection.execute(f'UPDATE capture_notes SET {field}=?', (value,))
    for operation in [lambda: repository.notes(capture.capture_id, 0, 'en'),
                      lambda: repository.notes_index(capture.capture_id, 'en'),
                      lambda: repository.export_notes(capture.capture_id, 'en', 'json'),
                      lambda: extract_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)]:
        with pytest.raises(SessionCorrupt):
            operation()
    assert service.calls == 1


def test_semantic_corruption_is_checked_even_with_updated_checksum(repository):
    capture, raw = prepared(repository)
    saved = extract_chunk(repository, Counting(), capture.capture_id, 0, 'en', raw.result_sha256)
    result = saved.result.model_copy(deep=True)
    result.highlights[0].text = 'fabricated statement'
    data = result.model_dump_json().encode()
    with sqlite3.connect(repository.path) as connection:
        connection.execute('UPDATE capture_notes SET data=?,result_sha256=?',
                           (data, hashlib.sha256(data).hexdigest()))
    with pytest.raises(SessionCorrupt):
        repository.notes(capture.capture_id, 0, 'en')


def test_faulty_extractor_cannot_mutate_the_reference(repository):
    capture, raw = prepared(repository)

    class Faulty(Counting):
        def extract(self, request):
            request.transcript.segments[0].text = 'invented'
            request.transcript.raw_text = 'invented'
            return super().extract(request)

    with pytest.raises(NotesFailed):
        extract_chunk(repository, Faulty(), capture.capture_id, 0, 'en', raw.result_sha256)
    assert repository.notes(capture.capture_id, 0, 'en') is None
    assert repository.transcript(capture.capture_id, 0, 'en') == raw


def test_concurrent_first_write_quota_and_delete(repository, monkeypatch):
    capture, raw = prepared(repository)
    result = Counting().extract(notes_request(raw))
    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = list(pool.map(lambda _: repository.save_notes(capture.capture_id, 0, 'en',
                             raw.result_sha256, result), range(2)))
    assert saved[0] == saved[1]
    monkeypatch.setattr(notes_store, 'MAX_NOTES_STORAGE_BYTES', 0)
    assert repository.save_notes(capture.capture_id, 0, 'en', raw.result_sha256, result) == saved[0]
    second = transcribe_chunk(repository, FakeASR(), capture.capture_id, 1, 'en')
    with pytest.raises(SessionQuota):
        extract_chunk(repository, Counting(), capture.capture_id, 1, 'en', second.result_sha256)
    repository.delete(capture.capture_id, 3)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT count(*) FROM capture_notes').fetchone()[0] == 0
    with pytest.raises(SessionNotFound):
        repository.save_notes(capture.capture_id, 0, 'en', raw.result_sha256, result)


def test_delete_during_extraction_cannot_resurrect(repository):
    capture, raw = prepared(repository)

    class Deleting(Counting):
        def extract(self, request):
            result = super().extract(request)
            repository.delete(capture.capture_id, 3)
            return result

    with pytest.raises(SessionNotFound):
        extract_chunk(repository, Deleting(), capture.capture_id, 0, 'en', raw.result_sha256)


def test_snapshot_exports_global_offsets_missing_pending_and_bounds(repository, monkeypatch):
    capture, raw = prepared(repository, 1)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 2, 'en')
    saved = extract_chunk(repository, Counting(), capture.capture_id, 1, 'en', raw.result_sha256)
    data = repository.export_notes(capture.capture_id, 'en', 'json')
    value = json.loads(data)
    assert value['counts'] == {'missing_transcript': 1, 'pending': 1, 'completed': 1}
    entry = value['entries'][1]
    assert entry['transcript'] == raw.model_dump(mode='json')
    assert entry['notes'] == saved.model_dump(mode='json')
    highlight = entry['classroom_highlights'][0]
    assert highlight['start_seconds'] == raw.start_sample / 16000 + saved.result.highlights[0].start_seconds
    assert highlight['text'] == raw.result.segments[0].text
    text = repository.export_notes(capture.capture_id, 'en', 'txt').decode()
    assert 'interrupted' in text and '不保证覆盖全部知识点' in text
    assert '尚未保存转录' in text and '尚未生成摘录' in text
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data))
    assert repository.export_notes(capture.capture_id, 'en', 'json') == data
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data) - 1)
    with pytest.raises(SessionQuota):
        repository.export_notes(capture.capture_id, 'en', 'json')


def test_private_api_cache_source_pin_and_validation(repository):
    capture, raw = prepared(repository)
    service = Counting()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_notes_service] = lambda: service
    try:
        with TestClient(app) as client:
            base = f'/api/v1/captures/{capture.capture_id}'
            path = base + '/chunks/0/notes'
            payload = {'language': 'en', 'source_transcript_sha256': raw.result_sha256}
            first = client.post(path, json=payload)
            assert first.status_code == 200 and first.headers['cache-control'] == 'no-store'
            assert first.json() == client.post(path, json=payload).json() == client.get(path).json()
            assert client.post(path, json={**payload, 'source_transcript_sha256': 'f' * 64}).status_code == 409
            assert client.post(path, json={**payload, 'max_highlights': 12}).status_code == 422
            assert client.get(base + '/chunks/1/notes').status_code == 404
            assert client.get(base + '/notes').json()['entries'][0]['state'] == 'completed'
            for format in ['json', 'txt']:
                response = client.get(base + '/notes/export?format=' + format)
                assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            assert service.calls == 1
    finally:
        app.dependency_overrides.clear()


def test_open_recording_cannot_generate_or_export(repository):
    from test_capture import wav

    from lecture_copilot.capture.models import CreateCapture
    capture = repository.create(CreateCapture(capture_id=uuid4(), title='Still recording'))
    repository.append(capture.capture_id, 0, wav())
    with pytest.raises(SessionConflict):
        repository.export_notes(capture.capture_id, 'en', 'json')
    with pytest.raises(SessionNotFound):
        extract_chunk(repository, Counting(), capture.capture_id, 0, 'en', 'f' * 64)


def test_result_budget_and_private_extractor_failure(repository, monkeypatch):
    capture, raw = prepared(repository)
    monkeypatch.setattr(notes_store, 'MAX_NOTES_BYTES', 100)
    with pytest.raises(SessionQuota):
        extract_chunk(repository, Counting(), capture.capture_id, 0, 'en', raw.result_sha256)
    assert repository.notes(capture.capture_id, 0, 'en') is None

    class Broken:
        def extract(self, request):
            raise ValueError('private fixture detail')

    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_notes_service] = lambda: Broken()
    try:
        with TestClient(app) as client:
            response = client.post(f'/api/v1/captures/{capture.capture_id}/chunks/0/notes',
                                   json={'language': 'en', 'source_transcript_sha256': raw.result_sha256})
            assert response.status_code == 502
            assert response.headers['cache-control'] == 'no-store'
            assert 'private fixture detail' not in response.text
            assert repository.transcript(capture.capture_id, 0, 'en') == raw
    finally:
        app.dependency_overrides.clear()

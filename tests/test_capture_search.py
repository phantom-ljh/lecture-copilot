import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture import wav
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture import search
from lecture_copilot.capture.models import CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.search import SearchRequest
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionQuota


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'search.db')


def save(repository, capture, sequence, texts, language='en'):
    result = FakeASR().transcribe(f'classroom-{capture.capture_id}-{sequence:03d}.wav',
                                 repository.audio(capture.capture_id, sequence), language)
    result.segments = [result.segments[0].model_copy(update={
        'text': text, 'start_seconds': index * .02, 'end_seconds': (index + 1) * .02})
        for index, text in enumerate(texts)]
    result.raw_text = ''.join(texts)
    return repository.save_transcript(capture.capture_id, sequence, language, result)


def test_pagination_literal_matching_missing_empty_and_language(repository):
    capture = closed_capture(repository, 4)
    raw = save(repository, capture, 0, [' Original ', '中文', ' İ ß ', '\ufeff'])
    save(repository, capture, 1, ['original again'])
    save(repository, capture, 2, ['\u0085'])
    page = repository.search_transcripts(capture.capture_id, SearchRequest(query=' ORIGINAL ', limit=1))
    assert page.total_hits == 2 and page.hits[0].text == ' Original '
    assert page.sources == [raw]
    assert [item.state for item in page.coverage] == ['completed', 'completed', 'empty', 'missing_transcript']
    next_page = repository.search_transcripts(capture.capture_id, SearchRequest(
        query='ORIGINAL', offset=1, limit=1, expected_snapshot_sha256=page.snapshot_sha256))
    assert next_page.hits[0].sequence == 1 and next_page.snapshot_sha256 == page.snapshot_sha256
    assert repository.search_transcripts(capture.capture_id, SearchRequest(query='i')).total_hits == 2
    assert repository.search_transcripts(capture.capture_id, SearchRequest(query='ss')).total_hits == 0
    assert repository.search_transcripts(capture.capture_id, SearchRequest(query='中文')).hits[0].segment_index == 1
    assert repository.search_transcripts(capture.capture_id, SearchRequest(query='\ufeff')).total_hits == 1
    assert repository.search_transcripts(capture.capture_id, SearchRequest(offset=99)).sources == []
    assert repository.search_transcripts(capture.capture_id, SearchRequest(language='zh')).total_hits == 0
    assert SQLiteCaptureRepository(repository.path).search_transcripts(capture.capture_id, page.request) == page


def test_global_range_preserves_full_sentences_and_half_open_points(repository):
    capture = closed_capture(repository, 2)
    save(repository, capture, 0, ['first', 'second', 'third'])
    save(repository, capture, 1, ['next'])
    ranged = repository.search_transcripts(capture.capture_id, SearchRequest(
        time_range={'start_seconds': .015, 'end_seconds': .035}))
    assert [(hit.start_seconds, hit.end_seconds) for hit in ranged.hits] == [(0, .02), (.02, .04)]
    assert all(hit.crosses_requested_boundary for hit in ranged.hits)
    second = repository.search_transcripts(capture.capture_id, SearchRequest(
        time_range={'start_seconds': .1, 'end_seconds': .12}))
    assert second.hits[0].sequence == 1 and second.hits[0].start_seconds == .1
    assert search.in_range(.1, .1, second.request.time_range)
    assert not search.in_range(.12, .12, second.request.time_range)
    assert not search.in_range(.08, .1, second.request.time_range)
    with pytest.raises(ValueError):
        repository.search_transcripts(capture.capture_id, SearchRequest(
            time_range={'start_seconds': 0, 'end_seconds': 10}))


def test_snapshot_changes_stop_old_pagination(repository):
    capture = closed_capture(repository, 2)
    save(repository, capture, 0, ['one', 'two'])
    first = repository.search_transcripts(capture.capture_id, SearchRequest(limit=1))
    save(repository, capture, 1, ['three'])
    with pytest.raises(SessionConflict):
        repository.search_transcripts(capture.capture_id, SearchRequest(
            offset=1, limit=1, expected_snapshot_sha256=first.snapshot_sha256))
    assert repository.search_transcripts(capture.capture_id, SearchRequest()).total_hits == 3


def test_all_sources_checked_even_after_page_is_full_and_budgets(repository, monkeypatch):
    capture = closed_capture(repository, 2)
    save(repository, capture, 0, ['one']); save(repository, capture, 1, ['two'])
    page = repository.search_transcripts(capture.capture_id, SearchRequest(limit=1))
    monkeypatch.setattr(search, 'MAX_SEARCH_OUTPUT_BYTES', len(page.model_dump_json().encode()))
    assert repository.search_transcripts(capture.capture_id, page.request) == page
    monkeypatch.setattr(search, 'MAX_SEARCH_OUTPUT_BYTES', 1)
    with pytest.raises(SessionQuota):
        repository.search_transcripts(capture.capture_id, page.request)
    monkeypatch.setattr(search, 'MAX_SEARCH_SCAN_BYTES', 1)
    with pytest.raises(SessionQuota):
        repository.search_transcripts(capture.capture_id, page.request)
    monkeypatch.undo()
    with sqlite3.connect(repository.path) as connection:
        connection.execute('UPDATE capture_transcripts SET data=? WHERE sequence=1', (b'broken',))
    with pytest.raises(SessionCorrupt):
        repository.search_transcripts(capture.capture_id, page.request)


def test_private_api_and_invalid_requests(repository):
    capture = closed_capture(repository, 1); save(repository, capture, 0, ['private original'])
    app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            path = f'/api/v1/captures/{capture.capture_id}/transcripts/search'
            response = client.post(path, json={'query': 'original'})
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            for payload in [{'query': 'private\nsecret'}, {'query': 'private secret' * 100},
                            {'offset': True}, {'limit': 26}, {'language': 'fr'},
                            {'time_range': {'start_seconds': 0, 'end_seconds': 1}},
                            {'query': 'private secret', 'unexpected': True}]:
                response = client.post(path, json=payload)
                assert response.status_code == 422 and response.headers['cache-control'] == 'no-store'
                assert 'private' not in response.text
            assert client.post(path, json={'expected_snapshot_sha256': 'f' * 64}).status_code == 409
            assert client.post(f'/api/v1/captures/{uuid4()}/transcripts/search', json={}).status_code == 404
            opened = repository.create(CreateCapture(capture_id=uuid4(), title='open'))
            repository.append(opened.capture_id, 0, wav())
            assert client.post(f'/api/v1/captures/{opened.capture_id}/transcripts/search', json={}).status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_python_pages_verified_in_browser_client(repository):
    if not shutil.which('node'):
        pytest.skip('Node required for cross-runtime provenance checks')
    capture = closed_capture(repository, 3)
    save(repository, capture, 0, [' Original <script>example</script> ', '中文', '\ufeff'])
    save(repository, capture, 1, ['\u0085'])
    requests = [SearchRequest(), SearchRequest(query='\u0085ORIGINAL\u00a0', limit=1),
                SearchRequest(offset=1, limit=1), SearchRequest(language='zh'),
                SearchRequest(time_range={'start_seconds': .015, 'end_seconds': .035})]
    pages = [repository.search_transcripts(capture.capture_id, request).model_dump(mode='json')
             for request in requests]
    payload = {'record': capture.model_dump(mode='json'), 'pages': pages}
    result = subprocess.run(['node', 'tests/js/classroom_search.cjs'],
                            cwd=Path(__file__).resolve().parents[1], input=json.dumps(payload),
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

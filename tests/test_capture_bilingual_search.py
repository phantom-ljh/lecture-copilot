import hashlib
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture_search import save
from test_capture_transcripts import closed_capture
from test_capture_translations import FakeTranslator

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture import bilingual_search
from lecture_copilot.capture.models import CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.search import SearchRequest
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionQuota


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'bilingual-search.db')


def translate(repository, capture, sequence, text='原始英文', language='en'):
    raw = save(repository, capture, sequence, [text], language)
    target = repository.save_translation(capture.capture_id, sequence, language, raw.result_sha256,
                                        FakeTranslator().translate(raw.result.raw_text))
    return raw, target


def test_chinese_literal_pagination_full_sources_and_restart(repository):
    capture = closed_capture(repository, 3)
    first, translated = translate(repository, capture, 0, ' original <script>example</script> ')
    translate(repository, capture, 1, 'different source')
    page = repository.search_translations(capture.capture_id, SearchRequest(query='测试译文', limit=1))
    assert page.total_hits == 2 and page.sources == [first] and page.translations == [translated]
    assert page.hits[0].text == '测试译文 7' and page.hits[0].requires_numeric_review
    assert [entry.state for entry in page.coverage] == ['completed', 'completed', 'missing_transcript']
    next_page = repository.search_translations(capture.capture_id, SearchRequest(query='测试译文', offset=1,
        limit=1, expected_snapshot_sha256=page.snapshot_sha256))
    assert next_page.hits[0].sequence == 1 and next_page.snapshot_sha256 == page.snapshot_sha256
    assert SQLiteCaptureRepository(repository.path).search_translations(capture.capture_id, page.request) == page
    assert repository.search_translations(capture.capture_id, SearchRequest(query='original')).total_hits == 0
    assert repository.search_translations(capture.capture_id, SearchRequest(language='auto')).total_hits == 0
    assert repository.search_translations(capture.capture_id, SearchRequest(offset=999)).sources == []
    assert repository.transcript(capture.capture_id, 0, 'en') == first


def test_whole_audio_chunk_time_range_half_open_without_fake_alignment(repository):
    capture = closed_capture(repository, 2)
    translate(repository, capture, 0); translate(repository, capture, 1)
    page = repository.search_translations(capture.capture_id, SearchRequest(
        time_range={'start_seconds': .1, 'end_seconds': .15}))
    assert page.alignment == 'whole-audio-chunk-v1'
    assert len(page.hits) == 1 and page.hits[0].sequence == 1
    assert page.hits[0].start_seconds == .1
    assert page.hits[0].end_seconds == (capture.chunks[1].start_sample + capture.chunks[1].sample_count) / 16000
    assert page.hits[0].crosses_requested_boundary and 'segment_index' not in page.hits[0].model_dump()
    with pytest.raises(ValueError):
        repository.search_translations(capture.capture_id, SearchRequest(
            time_range={'start_seconds': 0, 'end_seconds': .3}))


def test_complete_coverage_and_no_automatic_translation(repository):
    capture = closed_capture(repository, 6)
    translate(repository, capture, 0, language='auto')
    save(repository, capture, 1, [''], 'auto')
    save(repository, capture, 2, ['中文'], 'zh')
    # Actual detected language differs even in the requested English collection.
    raw = repository.transcript(capture.capture_id, 2, 'zh').result
    repository.save_transcript(capture.capture_id, 2, 'auto', raw)
    save(repository, capture, 3, ['a' * 6001], 'auto')
    save(repository, capture, 4, ['pending'], 'auto')
    page = repository.search_translations(capture.capture_id, SearchRequest(language='auto'))
    assert [entry.state for entry in page.coverage] == [
        'completed', 'empty', 'unsupported_language', 'unsupported_text', 'pending', 'missing_transcript']
    assert page.total_hits == 1
    assert repository.translation(capture.capture_id, 4, 'en') is None


def test_new_translation_changes_snapshot_even_without_matching_query(repository):
    capture = closed_capture(repository, 2)
    translate(repository, capture, 0)
    raw = save(repository, capture, 1, ['pending'])
    page = repository.search_translations(capture.capture_id, SearchRequest(query='not found'))
    repository.save_translation(capture.capture_id, 1, 'en', raw.result_sha256, FakeTranslator().translate(raw.result.raw_text))
    with pytest.raises(SessionConflict):
        repository.search_translations(capture.capture_id, SearchRequest(query='not found',
            expected_snapshot_sha256=page.snapshot_sha256))


@pytest.mark.parametrize('case', ['source_hash', 'target_checksum', 'source_checksum', 'numeric_review', 'oversized'])
def test_all_evidence_checked_after_full_page_and_outside_range(repository, case):
    capture = closed_capture(repository, 2)
    translate(repository, capture, 0); translate(repository, capture, 1)
    with sqlite3.connect(repository.path) as db:
        if case == 'numeric_review':
            data = json.loads(db.execute('SELECT data FROM capture_translations WHERE sequence=1').fetchone()[0])
            data['numeric_review']['requires_review'] = False
            blob = json.dumps(data).encode()
            db.execute('UPDATE capture_translations SET data=?,result_sha256=? WHERE sequence=1',
                       (blob, hashlib.sha256(blob).hexdigest()))
        else:
            table, column, value = {
                'source_hash': ('capture_translations', 'source_sha256', 'f' * 64),
                'target_checksum': ('capture_translations', 'result_sha256', 'f' * 64),
                'source_checksum': ('capture_transcripts', 'result_sha256', 'f' * 64),
                'oversized': ('capture_translations', 'data', b'x' * (256 * 1024 + 1)),
            }[case]
            db.execute(f'UPDATE {table} SET {column}=? WHERE sequence=1', (value,))
    with pytest.raises(SessionCorrupt):
        repository.search_translations(capture.capture_id, SearchRequest(limit=1,
            time_range={'start_seconds': 0, 'end_seconds': .05}))


def test_scan_and_output_budgets_no_partial_results(repository, monkeypatch):
    capture = closed_capture(repository, 1); translate(repository, capture, 0)
    page = repository.search_translations(capture.capture_id, SearchRequest())
    size = len(page.model_dump_json().encode())
    monkeypatch.setattr(bilingual_search, 'MAX_BILINGUAL_OUTPUT_BYTES', size)
    assert repository.search_translations(capture.capture_id, page.request) == page
    monkeypatch.setattr(bilingual_search, 'MAX_BILINGUAL_OUTPUT_BYTES', size - 1)
    with pytest.raises(SessionQuota):
        repository.search_translations(capture.capture_id, page.request)
    monkeypatch.setattr(bilingual_search, 'MAX_BILINGUAL_SCAN_BYTES', 1)
    monkeypatch.setattr(repository, '_transcript', lambda *args: pytest.fail('preflight must precede decoding'))
    with pytest.raises(SessionQuota):
        repository.search_translations(capture.capture_id, page.request)


def test_one_read_snapshot_during_concurrent_translation_commit(repository, monkeypatch):
    capture = closed_capture(repository, 2); translate(repository, capture, 0)
    raw = save(repository, capture, 1, ['pending'])
    with sqlite3.connect(repository.path) as db:
        db.execute('PRAGMA journal_mode=WAL')
    original = repository._translation
    changed = False

    def during_read(connection, source):
        nonlocal changed
        result = original(connection, source)
        if not changed:
            changed = True
            repository.save_translation(capture.capture_id, 1, 'en', raw.result_sha256,
                                        FakeTranslator().translate(raw.result.raw_text))
        return result
    monkeypatch.setattr(repository, '_translation', during_read)
    page = repository.search_translations(capture.capture_id, SearchRequest())
    assert page.total_hits == 1 and page.coverage[1].state == 'pending'
    fresh = repository.search_translations(capture.capture_id, SearchRequest())
    assert fresh.total_hits == 2 and fresh.snapshot_sha256 != page.snapshot_sha256


def test_private_api_validation_missing_open_and_busy_snapshot(repository):
    capture = closed_capture(repository, 1); translate(repository, capture, 0)
    app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            path = f'/api/v1/captures/{capture.capture_id}/translations/search'
            response = client.post(path, json={'query': '测试译文'})
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            assert response.json()['hits'][0]['text'] == '测试译文 7'
            for payload in [{'query': 'private\nsecret'}, {'query': '\ud800'}, {'offset': True}, {'limit': 26},
                            {'language': 'fr'}, {'time_range': {'start_seconds': 0, 'end_seconds': 1}},
                            {'unexpected': 'private secret'}]:
                invalid = client.post(path, content=json.dumps(payload), headers={'Content-Type': 'application/json'})
                assert invalid.status_code == 422 and invalid.headers['cache-control'] == 'no-store'
                assert 'private' not in invalid.text
            assert client.post(path, json={'expected_snapshot_sha256': 'f' * 64}).status_code == 409
            assert client.post(f'/api/v1/captures/{uuid4()}/translations/search', json={}).status_code == 404
            opened = repository.create(CreateCapture(capture_id=uuid4(), title='open'))
            assert client.post(f'/api/v1/captures/{opened.capture_id}/translations/search', json={}).status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_python_pages_independently_verified_by_browser_client(repository):
    if not shutil.which('node'):
        pytest.skip('Node required for cross-runtime evidence checks')
    capture = closed_capture(repository, 3)
    translate(repository, capture, 0, ' original <script>example</script> ')
    translate(repository, capture, 1, 'second original')
    pages = [repository.search_translations(capture.capture_id, request).model_dump(mode='json')
             for request in [SearchRequest(), SearchRequest(query='测试译文', limit=1),
                             SearchRequest(offset=1, limit=1), SearchRequest(query='absent'),
                             SearchRequest(time_range={'start_seconds': .1, 'end_seconds': .15})]]
    result = subprocess.run(['node', 'tests/js/classroom_bilingual_search.cjs'],
        cwd=Path(__file__).resolve().parents[1], input=json.dumps({'record': capture.model_dump(mode='json'), 'pages': pages}),
        capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

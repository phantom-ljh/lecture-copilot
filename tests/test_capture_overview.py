import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture import wav
from test_capture_search import save
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture import overview
from lecture_copilot.capture.models import CloseCapture, CreateCapture
from lecture_copilot.capture.overview import OverviewRequest
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionQuota


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'overview.db')


def test_whole_class_time_distribution_exact_sources_determinism_and_count(repository):
    capture = repository.create(CreateCapture(capture_id=uuid4(), title='long class'))
    for i in range(4):
        repository.append(capture.capture_id, i, wav(480000))
    capture = repository.close(capture.capture_id, CloseCapture(expected_chunks=4, state='completed'))
    originals = []
    for i in range(4):
        result = FakeASR().transcribe(f'classroom-{capture.capture_id}-{i:03d}.wav', repository.audio(capture.capture_id, i), 'en')
        result.segments = [result.segments[0].model_copy(update={
            'start_seconds': float(j * 10), 'end_seconds': float(j * 10 + 1),
            'text': f' remember definition {i} ' if j == 1 else f' plain phrase {i} '}) for j in range(3)]
        result.raw_text = ''.join(s.text for s in result.segments)
        originals.append(repository.save_transcript(capture.capture_id, i, 'en', result))
    page = repository.overview(capture.capture_id, OverviewRequest(max_highlights=4))
    assert [(h.sequence, h.segment_index) for h in page.hits] == [(i, 1) for i in range(4)]
    assert [h.start_seconds for h in page.hits] == [10, 40, 70, 100]
    assert page.eligible_segment_count == 12 and page.omitted_segment_count == 8
    assert page.sources == originals
    assert SQLiteCaptureRepository(repository.path).overview(capture.capture_id, page.request) == page
    for h in page.hits:
        assert h.text == originals[h.sequence].result.segments[h.segment_index].text
    assert all(repository.transcript(capture.capture_id, i, 'en') == originals[i] for i in range(4))


def test_sparse_buckets_fill_count_ties_stable_and_large_limit(repository):
    capture = closed_capture(repository, 1)
    save(repository, capture, 0, ['same', 'same', 'same', 'same'])
    page = repository.overview(capture.capture_id, OverviewRequest(max_highlights=24))
    assert [h.segment_index for h in page.hits] == [0, 1, 2, 3] and page.omitted_segment_count == 0
    with sqlite3.connect(repository.path) as db:
        # Create a valid source with coincident timestamps before calculating the saved checksum.
        import hashlib
        data = json.loads(db.execute('SELECT data FROM capture_transcripts').fetchone()[0])
        for segment in data['segments']:
            segment['start_seconds'] = 0.; segment['end_seconds'] = .01
        blob = json.dumps(data).encode()
        db.execute('UPDATE capture_transcripts SET data=?,result_sha256=?', (blob, hashlib.sha256(blob).hexdigest()))
    result = repository.overview(capture.capture_id, OverviewRequest(max_highlights=3))
    assert [h.segment_index for h in result.hits] == [0, 1, 2]


def test_range_preserves_whole_sentences_missing_empty_and_language(repository):
    capture = closed_capture(repository, 3)
    save(repository, capture, 0, ['first', 'second', 'third']); save(repository, capture, 1, ['\u0085'])
    page = repository.overview(capture.capture_id, OverviewRequest(time_range={'start_seconds': .015, 'end_seconds': .035}))
    assert [h.text for h in page.hits] == ['first', 'second']
    assert all(h.crosses_requested_boundary for h in page.hits)
    assert [c.state for c in page.coverage] == ['completed', 'empty', 'missing_transcript']
    assert repository.overview(capture.capture_id, OverviewRequest(language='zh')).hits == []
    assert repository.overview(capture.capture_id, OverviewRequest(time_range={'start_seconds': .1, 'end_seconds': .15})).eligible_segment_count == 0


def test_empty_saved_class_and_stale_source_snapshot(repository):
    empty = repository.create(CreateCapture(capture_id=uuid4(), title='empty'))
    repository.close(empty.capture_id, CloseCapture(expected_chunks=0, state='interrupted'))
    assert repository.overview(empty.capture_id, OverviewRequest()).eligible_segment_count == 0
    capture = closed_capture(repository, 2); save(repository, capture, 0, ['first'])
    page = repository.overview(capture.capture_id, OverviewRequest())
    save(repository, capture, 1, ['second'])
    with pytest.raises(SessionConflict):
        repository.overview(capture.capture_id, OverviewRequest(expected_snapshot_sha256=page.snapshot_sha256))


def test_corruption_outside_range_never_produces_partial_overview(repository):
    capture = closed_capture(repository, 2)
    save(repository, capture, 0, ['first']); save(repository, capture, 1, ['second'])
    with sqlite3.connect(repository.path) as db:
        db.execute('UPDATE capture_transcripts SET data=? WHERE sequence=1', (b'broken',))
    with pytest.raises(SessionCorrupt):
        repository.overview(capture.capture_id, OverviewRequest(max_highlights=1,
            time_range={'start_seconds': 0, 'end_seconds': .05}))


def test_scan_before_decode_and_exact_output_budget(repository, monkeypatch):
    capture = closed_capture(repository, 1); save(repository, capture, 0, ['first'])
    page = repository.overview(capture.capture_id, OverviewRequest())
    monkeypatch.setattr(overview, 'MAX_OVERVIEW_OUTPUT_BYTES', len(page.model_dump_json().encode()))
    assert repository.overview(capture.capture_id, page.request) == page
    monkeypatch.setattr(overview, 'MAX_OVERVIEW_OUTPUT_BYTES', 1)
    with pytest.raises(SessionQuota):
        repository.overview(capture.capture_id, page.request)
    monkeypatch.setattr(overview, 'MAX_OVERVIEW_SCAN_BYTES', 1)
    monkeypatch.setattr(repository, '_transcript', lambda *args: pytest.fail('decode before preflight'))
    with pytest.raises(SessionQuota):
        repository.overview(capture.capture_id, page.request)


def test_snapshot_does_not_mix_concurrent_source_commit(repository, monkeypatch):
    capture = closed_capture(repository, 2); save(repository, capture, 0, ['first'])
    with sqlite3.connect(repository.path) as db:
        db.execute('PRAGMA journal_mode=WAL')
    original = repository._transcript; changed = False

    def during_read(*args):
        nonlocal changed
        value = original(*args)
        if not changed:
            changed = True; save(repository, capture, 1, ['second'])
        return value
    monkeypatch.setattr(repository, '_transcript', during_read)
    page = repository.overview(capture.capture_id, OverviewRequest())
    assert page.eligible_segment_count == 1 and page.coverage[1].state == 'missing_transcript'
    assert repository.overview(capture.capture_id, OverviewRequest()).eligible_segment_count == 2


@pytest.mark.parametrize('payload', [{'max_highlights': True}, {'max_highlights': 25}, {'max_highlights': 0},
    {'language': 'fr'}, {'unexpected': 'private speech'}, {'time_range': {'start_seconds': 0, 'end_seconds': 100}}])
def test_private_api_invalid_requests_and_open_capture(repository, payload):
    capture = closed_capture(repository, 1); save(repository, capture, 0, ['original'])
    app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            path = f'/api/v1/captures/{capture.capture_id}/overview'
            response = client.post(path, json=payload)
            assert response.status_code == 422 and response.headers['cache-control'] == 'no-store'
            assert 'private speech' not in response.text
            assert client.post(path, json={}).status_code == 200
            opened = repository.create(CreateCapture(capture_id=uuid4(), title='open'))
            assert client.post(f'/api/v1/captures/{opened.capture_id}/overview', json={}).status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_browser_cross_runtime_validation(repository):
    if not shutil.which('node'):
        pytest.skip('Node required')
    capture = closed_capture(repository, 3)
    save(repository, capture, 0, [' original <script>example</script> ', ' remember 7 ', ' third '])
    save(repository, capture, 1, [' second chunk '])
    pages = [repository.overview(capture.capture_id, r).model_dump(mode='json') for r in [OverviewRequest(),
        OverviewRequest(max_highlights=1), OverviewRequest(language='zh'),
        OverviewRequest(time_range={'start_seconds': .015, 'end_seconds': .035})]]
    result = subprocess.run(['node', 'tests/js/classroom_overview.cjs'], cwd=Path(__file__).resolve().parents[1],
        input=json.dumps({'record': capture.model_dump(mode='json'), 'pages': pages}), capture_output=True, text=True,
        check=False, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr

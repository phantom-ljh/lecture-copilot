import hashlib
import json
import math

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture
from test_capture_translations import FakeTranslator

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture.progress import caption_progress
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.capture.translation_store import PROGRESS_BATCH_SIZE
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionCorrupt


@pytest.fixture
def populated(tmp_path):
    repo = SQLiteCaptureRepository(tmp_path / 'progress.db')
    capture = closed_capture(repo, 19)
    for sequence in (0, 7, 8, 15, 16, 18):
        raw = transcribe_chunk(repo, FakeASR(), capture.capture_id, sequence, 'en')
        if sequence != 8:
            translate_chunk(repo, FakeTranslator(), capture.capture_id, sequence, 'en', raw.result_sha256)
    transcribe_chunk(repo, FakeASR(), capture.capture_id, 8, 'auto')
    return repo, capture


def test_sparse_batches_match_individual_validated_reads_and_bound_queries(populated, monkeypatch):
    repo, capture = populated
    expected = []
    from lecture_copilot.capture.translations import eligibility
    for chunk in capture.chunks:
        raw = repo.transcript(capture.capture_id, chunk.sequence, 'en')
        translated = repo.translation(capture.capture_id, chunk.sequence, 'en')
        expected.append((chunk.sequence, 'completed' if translated else eligibility(raw),
                         raw.result_sha256 if raw else None, translated.translation_sha256 if translated else None))
    queries, original = [], repo._connect
    def connect():
        connection = original(); connection.set_trace_callback(queries.append)
        return connection
    monkeypatch.setattr(repo, '_connect', connect)
    progress = caption_progress(repo, capture.capture_id, 'en', True)
    assert [(e.sequence, e.state, e.source_transcript_sha256, e.translation_sha256)
            for e in progress.translations.entries] == expected
    batches = [q for q in queries if q.startswith('SELECT t.sequence')]
    assert len(batches) == math.ceil(capture.chunk_count / PROGRESS_BATCH_SIZE)
    assert all('LIMIT 8' in q for q in batches)
    assert not any('WHERE capture_id=' in q and 'AND sequence=' in q and 'capture_transcripts' in q
                   for q in queries if q.startswith('SELECT'))
    assert 'original text' not in progress.model_dump_json()
    assert repo.translation_index(capture.capture_id, 'auto').entries[8].state == 'pending'


@pytest.mark.parametrize('table', ['capture_transcripts', 'capture_translations'])
@pytest.mark.parametrize('damage', ['checksum', 'forged_checksum', 'source', 'empty', 'oversize'])
def test_batch_boundaries_preserve_corruption_validation(populated, table, damage):
    repo, capture = populated
    column = 'result_sha256'
    with repo._connect() as connection:
        if damage == 'source':
            if table == 'capture_translations':
                connection.execute('UPDATE capture_translations SET source_sha256=? WHERE sequence=16', ('f'*64,))
            else:
                data = json.loads(connection.execute('SELECT data FROM capture_transcripts WHERE sequence=16').fetchone()[0])
                data['source']['sha256'] = 'f'*64
                content = json.dumps(data).encode()
                connection.execute('UPDATE capture_transcripts SET data=?,result_sha256=? WHERE sequence=16',
                                   (content, hashlib.sha256(content).hexdigest()))
        else:
            content = b'{}' if damage in ('checksum', 'forged_checksum') else b'' if damage == 'empty' else b'x'*(2*1024*1024+1)
            if damage == 'forged_checksum':
                connection.execute(f'UPDATE {table} SET data=?,{column}=? WHERE sequence=16',
                                   (content, hashlib.sha256(content).hexdigest()))
            else:
                connection.execute(f'UPDATE {table} SET data=? WHERE sequence=16', (content,))
    with pytest.raises(SessionCorrupt):
        caption_progress(repo, capture.capture_id, 'en', True)


def test_only_text_free_progress_compressed_and_decoded_receipts_equal(populated, monkeypatch):
    repo, capture = populated
    monkeypatch.setitem(app.dependency_overrides, get_capture_repository, lambda: repo)
    path = f'/api/v1/captures/{capture.capture_id}'
    with TestClient(app) as client:
        plain = client.get(path + '/progress?include_translation=true', headers={'Accept-Encoding':'identity'})
        zipped = client.get(path + '/progress?include_translation=true', headers={'Accept-Encoding':'gzip'})
        assert plain.status_code == zipped.status_code == 200
        assert zipped.json() == plain.json()
        assert 'content-encoding' not in plain.headers
        assert zipped.headers['content-encoding'] == 'gzip'
        assert 'Accept-Encoding' in zipped.headers['vary']
        assert zipped.headers['cache-control'] == 'no-store'
        assert int(zipped.headers['content-length']) < len(plain.content)
        assert 'content-encoding' not in client.get(path + '/chunks/0/audio', headers={'Accept-Encoding':'gzip'}).headers
        assert 'content-encoding' not in client.get(path + '/chunks/0/transcript?language=en', headers={'Accept-Encoding':'gzip'}).headers

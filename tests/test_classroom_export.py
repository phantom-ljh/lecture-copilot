import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture import exporting
from lecture_copilot.capture.models import CloseCapture, CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionQuota


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'sessions.sqlite3')


def test_json_export_preserves_raw_evidence_missing_and_language_isolation(repository):
    capture = closed_capture(repository, count=3)
    service = FakeASR()
    saved = transcribe_chunk(repository, service, capture.capture_id, 1, 'en')
    transcribe_chunk(repository, service, capture.capture_id, 2, 'zh')
    payload = json.loads(repository.export_transcripts(capture.capture_id, 'en', 'json'))
    assert payload['capture'] == capture.model_dump(mode='json')
    assert payload['transcripts'] == [None, saved.model_dump(mode='json'), None]
    assert payload['missing_sequences'] == [0, 2]
    assert payload['completed_count'] == 1 and payload['complete'] is False
    assert payload['time_basis'] == 'sample_offset_seconds'
    assert payload['transcripts'][1]['result']['raw_text'] == ' original text '
    assert payload['transcripts'][1]['start_sample'] == 1600
    assert len(service.calls) == 2


def test_text_export_preserves_unicode_whitespace_and_distinguishes_empty(repository):
    capture = closed_capture(repository, count=3)
    service = FakeASR()
    result = service.transcribe(f'classroom-{capture.capture_id}-000.wav', repository.audio(capture.capture_id, 0), 'en')
    result.raw_text = result.segments[0].text = '  原文\n<script>★\u0085 '
    repository.save_transcript(capture.capture_id, 0, 'en', result)
    result = service.transcribe(f'classroom-{capture.capture_id}-001.wav', repository.audio(capture.capture_id, 1), 'en')
    result.raw_text = ''; result.segments = []
    repository.save_transcript(capture.capture_id, 1, 'en', result)
    text = repository.export_transcripts(capture.capture_id, 'en', 'txt').decode()
    assert '[原始文字开始]\n  原文\n<script>★\u0085 \n[原始文字结束]' in text
    assert '识别结果为空，不代表未转录' in text
    assert '尚未保存转录；此处不代表静音' in text
    assert text.index('音频段 1') < text.index('音频段 2') < text.index('音频段 3')
    assert '已保存转录：2 / 3' in text and '录制状态：interrupted' in text


@pytest.mark.parametrize('format', ['json', 'txt'])
def test_corrupt_later_chunk_fails_entire_export(repository, format):
    capture = closed_capture(repository)
    service = FakeASR()
    for sequence in range(2):
        transcribe_chunk(repository, service, capture.capture_id, sequence, 'en')
    with sqlite3.connect(repository.path) as connection:
        connection.execute('UPDATE capture_transcripts SET data=? WHERE sequence=1', (b'corrupt',))
    with pytest.raises(SessionCorrupt):
        repository.export_transcripts(capture.capture_id, 'en', format)


@pytest.mark.parametrize('format', ['json', 'txt'])
def test_export_exact_byte_limit_and_one_byte_over(repository, monkeypatch, format):
    capture = closed_capture(repository)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 0, 'en')
    data = repository.export_transcripts(capture.capture_id, 'en', format)
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data))
    assert repository.export_transcripts(capture.capture_id, 'en', format) == data
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data) - 1)
    with pytest.raises(SessionQuota):
        repository.export_transcripts(capture.capture_id, 'en', format)


def test_empty_closed_capture_and_open_capture_export(repository):
    from uuid import uuid4
    capture = repository.create(CreateCapture(capture_id=uuid4(), title='empty'))
    with pytest.raises(SessionConflict):
        repository.export_transcripts(capture.capture_id, 'en', 'json')
    repository.close(capture.capture_id, CloseCapture(expected_chunks=0, state='interrupted'))
    payload = json.loads(repository.export_transcripts(capture.capture_id, 'en', 'json'))
    assert payload['complete'] is True and payload['transcripts'] == []
    assert payload['capture']['state'] == 'interrupted'  # Complete TEXT coverage does not mean intact audio.


def test_export_keeps_one_read_snapshot_during_concurrent_commit(repository, monkeypatch):
    capture = closed_capture(repository)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 0, 'en')
    # WAL lets a writer commit while this read transaction remains open.
    with sqlite3.connect(repository.path) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
    first_read = Event(); written = Event(); original = repository._transcript
    def delayed(connection, *args, **kwargs):
        value = original(connection, *args, **kwargs)
        if args[1] == 0:
            first_read.set(); assert written.wait(5)
        return value
    monkeypatch.setattr(repository, '_transcript', delayed)
    def write():
        assert first_read.wait(5)
        transcribe_chunk(SQLiteCaptureRepository(repository.path), FakeASR(), capture.capture_id, 1, 'en')
        written.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(write)
        payload = json.loads(repository.export_transcripts(capture.capture_id, 'en', 'json'))
        future.result()
    assert payload['missing_sequences'] == [1]
    assert len(repository.transcript_index(capture.capture_id, 'en').completed) == 2


def test_export_api_is_private_cached_only_and_downloadable(repository):
    capture = closed_capture(repository)
    service = FakeASR()
    transcribe_chunk(repository, service, capture.capture_id, 0, 'en')
    app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            path = f'/api/v1/captures/{capture.capture_id}/transcripts/export'
            for format, mime in [('json', 'application/json'), ('txt', 'text/plain')]:
                response = client.get(path, params={'format': format})
                assert response.status_code == 200
                assert response.headers['cache-control'] == 'no-store'
                assert response.headers['content-type'].startswith(mime)
                assert response.headers['x-content-type-options'] == 'nosniff'
                assert response.headers['content-disposition'].endswith(f'-en.{format}"')
            assert client.get(path + '?language=invalid').status_code == 422
            assert client.get(path + '?format=html').status_code == 422
            repository.delete(capture.capture_id, 2)
            assert client.get(path).status_code == 404
        assert len(service.calls) == 1
    finally:
        app.dependency_overrides.clear()


def test_actual_backend_snapshot_converts_without_mutating_evidence(repository):
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which('node'):
        pytest.skip('Node required for backend/subtitle compatibility')
    capture = closed_capture(repository, count=2)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 1, 'en')
    raw = repository.export_transcripts(capture.capture_id, 'en', 'json')
    script = """
const {build} = require('./src/lecture_copilot/web/classroom-subtitles.js');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
process.stdout.write(build(source.capture, source.requested_language, source).json);
"""
    result = subprocess.run(['node', '-e', script], input=raw, capture_output=True,
                            cwd=Path(__file__).resolve().parents[1], check=False)
    assert result.returncode == 0, result.stderr.decode()
    bundle = json.loads(result.stdout)
    assert bundle['source'] == json.loads(raw)
    assert bundle['source']['missing_sequences'] == [0]
    assert bundle['cues'][0]['start_ms'] == 100
    assert bundle['cues'][0]['end_ms'] == 150
    assert repository.export_transcripts(capture.capture_id, 'en', 'json') == raw

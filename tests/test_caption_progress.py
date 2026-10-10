import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture
from test_capture_translations import FakeTranslator

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture.progress import caption_progress
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionCorrupt


@pytest.fixture
def prepared(tmp_path):
    repository = SQLiteCaptureRepository(tmp_path / "classroom.db")
    record = closed_capture(repository, 3)
    first = transcribe_chunk(repository, FakeASR(), record.capture_id, 0, "en")
    transcribe_chunk(repository, FakeASR(), record.capture_id, 1, "en")
    translate_chunk(repository, FakeTranslator(), record.capture_id, 0, "en", first.result_sha256)
    return repository, record


def test_combined_indices_equal_existing_validators_without_private_content(prepared):
    repository, capture = prepared
    value = caption_progress(repository, capture.capture_id, "en", True)
    assert value.transcripts == repository.transcript_index(capture.capture_id, "en")
    assert value.translations == repository.translation_index(capture.capture_id, "en")
    assert [e.state for e in value.translations.entries] == ["completed", "pending", "missing_transcript"]
    payload = value.model_dump_json()
    assert "original text" not in payload and "测试译文" not in payload
    assert "raw_text" not in payload and "translated_text" not in payload


def test_one_connection_and_translation_opt_out(prepared, monkeypatch):
    repository, capture = prepared
    connect = repository._connect
    calls = []

    def track():
        connection = connect()
        connection.set_trace_callback(calls.append)
        return connection

    monkeypatch.setattr(repository, "_connect", track)
    monkeypatch.setattr(repository, "_translation_index", lambda *args: pytest.fail("unrequested translation read"))
    value = caption_progress(repository, capture.capture_id, "en", False)
    assert value.translations is None
    assert calls.count("BEGIN") == 1
    assert not any("capture_translations" in query for query in calls if query.startswith("SELECT"))


@pytest.mark.parametrize("table", ["capture_transcripts", "capture_translations"])
def test_corrupt_saved_evidence_rejected_with_translation_requested(prepared, table):
    repository, capture = prepared
    with repository._connect() as connection:
        connection.execute(f"UPDATE {table} SET data=? WHERE sequence=0", (b'{}',))
    with pytest.raises(SessionCorrupt):
        caption_progress(repository, capture.capture_id, "en", True)


def test_snapshot_does_not_mix_new_audio_commit(tmp_path, monkeypatch):
    from test_capture import wav

    from lecture_copilot.capture.models import CreateCapture

    repository = SQLiteCaptureRepository(tmp_path / "snapshot.db")
    capture = repository.create(CreateCapture(capture_id=uuid4(), title="Snapshot"))
    repository.append(capture.capture_id, 0, wav())
    # WAL permits a concurrent writer while our read snapshot stays fixed.
    with repository._connect() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
    original = repository._transcript_index

    def append_after_snapshot(connection, record, language):
        repository.append(capture.capture_id, 1, wav())
        return original(connection, record, language)

    monkeypatch.setattr(repository, "_transcript_index", append_after_snapshot)
    result = caption_progress(repository, capture.capture_id, "en", True)
    assert result.transcripts.chunk_count == result.translations.chunk_count == 1
    assert len(result.translations.entries) == 1
    assert repository.load(capture.capture_id).chunk_count == 2


def test_private_api_language_isolation_and_bad_query(prepared, monkeypatch):
    repository, capture = prepared
    monkeypatch.setitem(app.dependency_overrides, get_capture_repository, lambda: repository)
    path = f"/api/v1/captures/{capture.capture_id}/progress"
    with TestClient(app) as client:
        response = client.get(path + "?language=en&include_translation=true")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json() == json.loads(caption_progress(repository, capture.capture_id, "en", True).model_dump_json())
        auto = client.get(path + "?language=auto&include_translation=true").json()
        assert auto["transcripts"]["completed"] == []
        assert all(e["state"] == "missing_transcript" for e in auto["translations"]["entries"])
        assert client.get(path).json()["translations"] is None
        assert client.get(path + "?language=bad").status_code == 422
        assert client.get(path + "?include_translation=bad").status_code == 422
        assert client.get(f"/api/v1/captures/{uuid4()}/progress").status_code == 404

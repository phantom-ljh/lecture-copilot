import hashlib
import sqlite3
import struct
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture import repository as storage_module
from lecture_copilot.capture.models import MAX_CHUNK_BYTES, CloseCapture, CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository, wav_samples
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)


def wav(samples=1600, value=123):
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + samples * 2, b"WAVE", b"fmt ",
                       16, 1, 1, 16000, 32000, 2, 16, b"data", samples * 2) + struct.pack(
                           "<h", value) * samples


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / "private" / "sessions.sqlite3")


def create(repository):
    request = CreateCapture(capture_id=uuid4(), title="Lecture <script>fixture</script>")
    return repository.create(request)


def test_ordered_independent_segments_survive_restart_and_close(repository):
    record = create(repository)
    first, second = wav(), wav(321)
    repository.append(record.capture_id, 0, first)
    detail = repository.append(record.capture_id, 1, second)
    assert detail.total_samples == 1921
    assert [(c.sequence, c.start_sample, c.sample_count) for c in detail.chunks] == [
        (0, 0, 1600), (1, 1600, 321)]
    assert detail.chunks[0].sha256 == hashlib.sha256(first).hexdigest()
    fresh = SQLiteCaptureRepository(repository.path)
    assert fresh.load(record.capture_id) == detail
    assert fresh.audio(record.capture_id, 0) == first
    close = CloseCapture(expected_chunks=2, state="completed")
    ended = fresh.close(record.capture_id, close)
    assert ended.state == "completed" and ended.ended_at
    assert fresh.close(record.capture_id, close) == ended
    assert fresh.append(record.capture_id, 1, second) == ended
    with pytest.raises(SessionConflict):
        fresh.append(record.capture_id, 2, first)


def test_create_retries_conflicting_uuid_and_tombstone(repository):
    record = create(repository)
    request = CreateCapture(capture_id=record.capture_id, title=record.title)
    assert repository.create(request) == record
    with pytest.raises(SessionConflict):
        repository.create(request.model_copy(update={"title": "changed"}))
    repository.append(record.capture_id, 0, wav())
    with pytest.raises(SessionConflict):
        repository.delete(record.capture_id, 0)
    repository.delete(record.capture_id, 1)
    with pytest.raises(SessionNotFound):
        repository.load(record.capture_id)
    with pytest.raises(SessionConflict):
        repository.create(request)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute("SELECT count(*) FROM capture_chunks").fetchone()[0] == 0


def test_sequence_conflict_and_stale_close_do_not_mutate(repository):
    record = create(repository)
    with pytest.raises(SessionConflict):
        repository.append(record.capture_id, 1, wav())
    repository.append(record.capture_id, 0, wav())
    with pytest.raises(SessionConflict):
        repository.append(record.capture_id, 0, wav(value=124))
    with pytest.raises(SessionConflict):
        repository.close(record.capture_id, CloseCapture(expected_chunks=0, state="completed"))
    assert repository.load(record.capture_id).state == "open"
    repository.close(record.capture_id, CloseCapture(expected_chunks=1, state="interrupted"))
    with pytest.raises(SessionConflict):
        repository.close(record.capture_id, CloseCapture(expected_chunks=1, state="completed"))


@pytest.mark.parametrize("change", [
    lambda data: data[:20] + b"\x03\x00" + data[22:],  # float encoding
    lambda data: data[:22] + b"\x02\x00" + data[24:],  # stereo
    lambda data: data[:24] + struct.pack("<I", 48000) + data[28:],
    lambda data: data[:40] + struct.pack("<I", 100) + data[44:],
    lambda data: data + b"\x00", lambda data: data[:44],
    lambda data: b"\x1aE\xdf\xa3" + data[4:], lambda data: wav(480001),
])
def test_canonical_format_rejects_inconsistent_or_encoded_fragments(change):
    with pytest.raises(ValueError):
        wav_samples(change(wav()))


def test_concurrent_identical_and_conflicting_appends(repository):
    record = create(repository)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: repository.append(record.capture_id, 0, wav()), range(2)))
    assert all(result.chunk_count == 1 for result in results)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def append(value):
            try:
                return repository.append(record.capture_id, 1, wav(value=value))
            except SessionConflict:
                return None
        results = list(pool.map(append, [123, 124]))
    assert sum(result is not None for result in results) == 1
    assert repository.load(record.capture_id).chunk_count == 2


def test_quota_uses_blob_lengths_and_identical_retry_at_capacity(repository, monkeypatch):
    record = create(repository)
    monkeypatch.setattr(storage_module, "MAX_CAPTURE_BYTES", len(wav()))
    repository.append(record.capture_id, 0, wav())
    assert repository.append(record.capture_id, 0, wav()).chunk_count == 1
    with pytest.raises(SessionQuota):
        repository.append(record.capture_id, 1, wav())
    assert repository.load(record.capture_id).chunk_count == 1
    monkeypatch.setattr(storage_module, "MAX_CAPTURES", 1)
    with pytest.raises(SessionQuota):
        create(repository)


@pytest.mark.parametrize("column,value", [("start_sample", 99), ("sample_count", 1),
                                           ("sequence", 1), ("sha256", "invalid")])
def test_metadata_corruption_fails_closed(repository, column, value):
    record = create(repository)
    repository.append(record.capture_id, 0, wav())
    with sqlite3.connect(repository.path) as connection:
        connection.execute(f"UPDATE capture_chunks SET {column}=?", (value,))
    with pytest.raises(SessionCorrupt):
        repository.load(record.capture_id)


def test_audio_corruption_cannot_be_replayed_or_overwritten(repository):
    record = create(repository)
    repository.append(record.capture_id, 0, wav())
    with sqlite3.connect(repository.path) as connection:
        connection.execute("UPDATE capture_chunks SET data=?", (wav(value=999),))
    with pytest.raises(SessionCorrupt):
        repository.audio(record.capture_id, 0)
    with pytest.raises(SessionCorrupt):
        repository.append(record.capture_id, 0, wav())


def test_two_hour_and_sequence_bounds(repository):
    record = create(repository)
    data = wav(480000)
    for sequence in range(240):
        repository.append(record.capture_id, sequence, data)
    assert repository.load(record.capture_id).total_samples == 115200000
    with pytest.raises(SessionQuota):
        repository.append(record.capture_id, 240, data)
    with pytest.raises(ValueError):
        repository.append(record.capture_id, 720, data)


def test_private_api_recovery_pagination_and_bounded_body(repository):
    app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            base = "/api/v1/captures"
            identifier = str(uuid4())
            response = client.post(base, json={"capture_id": identifier, "title": "Private title"})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            path = f"{base}/{identifier}/chunks/0"
            assert client.put(path, content=wav(), headers={"Content-Type": "audio/webm"}).status_code == 415
            assert client.put(path, content=b"x" * (MAX_CHUNK_BYTES + 1),
                              headers={"Content-Type": "audio/wav"}).status_code == 413
            assert client.put(path, content=wav(), headers={"Content-Type": "audio/wav"}).status_code == 200
            assert client.get(base + "?offset=1").json() == []
            assert "chunks" not in client.get(base).json()[0]
            detail = client.get(base + "/" + identifier).json()
            assert detail["state"] == "open" and detail["total_samples"] == 1600
            audio = client.get(path + "/audio")
            assert audio.content == wav() and audio.headers["x-content-type-options"] == "nosniff"
            assert audio.headers["cache-control"] == "no-store"
            assert client.post(base + "/" + identifier + "/close", json={
                "expected_chunks": 1, "state": "interrupted"}).status_code == 200
            invalid = client.post(base, json={"capture_id": identifier, "title": "Private\x00secret"})
            assert invalid.status_code == 422 and "secret" not in invalid.text
            assert client.delete(base + "/" + identifier + "?expected_chunks=1").status_code == 204
            assert client.get(path + "/audio").status_code == 404
    finally:
        app.dependency_overrides.pop(get_capture_repository, None)


def test_append_close_race_never_allows_audio_after_seal(repository):
    record = create(repository)
    repository.append(record.capture_id, 0, wav())
    def append():
        try:
            repository.append(record.capture_id, 1, wav())
            return "appended"
        except SessionConflict:
            return "append conflict"
    def close():
        try:
            repository.close(record.capture_id, CloseCapture(expected_chunks=1, state="completed"))
            return "closed"
        except SessionConflict:
            return "close conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(append), pool.submit(close)]
        states = [task.result() for task in results]
    assert states in [["appended", "close conflict"], ["append conflict", "closed"]]
    saved = repository.load(record.capture_id)
    assert (saved.state, saved.chunk_count) in [("open", 2), ("completed", 1)]


def test_append_delete_race_never_leaves_orphaned_audio(repository):
    record = create(repository)
    def append():
        try:
            repository.append(record.capture_id, 0, wav())
        except SessionNotFound:
            pass
    def delete():
        try:
            repository.delete(record.capture_id, 0)
        except SessionConflict:
            repository.delete(record.capture_id, 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(append), pool.submit(delete)]
        for task in results:
            task.result()
    with pytest.raises(SessionNotFound):
        repository.load(record.capture_id)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute("SELECT count(*) FROM capture_chunks").fetchone()[0] == 0


def test_wrong_sqlite_blob_type_is_a_private_integrity_failure(repository):
    record = create(repository)
    repository.append(record.capture_id, 0, wav())
    with sqlite3.connect(repository.path) as connection:
        connection.execute("UPDATE capture_chunks SET data=?", ("x" * len(wav()),))
    with pytest.raises(SessionCorrupt):
        repository.audio(record.capture_id, 0)
    with pytest.raises(SessionCorrupt):
        repository.append(record.capture_id, 0, wav())


def test_ten_second_hour_survives_restart_and_close(repository):
    record = create(repository)
    data = wav(160000)
    for sequence in range(360):
        repository.append(record.capture_id, sequence, data)
    fresh = SQLiteCaptureRepository(repository.path)
    ended = fresh.close(record.capture_id, CloseCapture(expected_chunks=360, state="completed"))
    assert ended.chunk_count == 360 and ended.total_samples == 16000 * 3600
    assert ended.chunks[-1].start_sample == 359 * 160000
    assert fresh.audio(record.capture_id, 359) == data
    assert fresh.transcript_index(record.capture_id, "en").chunk_count == 360
    summaries = fresh.summary_index(record.capture_id, "en")
    assert len(summaries.entries) == 90 and summaries.entries[-1].end_sequence == 359
    assert fresh.append(record.capture_id, 359, data) == ended
    with pytest.raises(ValueError):
        fresh.append(record.capture_id, 720, data)


@pytest.mark.parametrize('seconds,count', [(10, 720), (15, 480)])
def test_two_hour_short_cadence_survives_restart_and_quota(repository, seconds, count):
    record = create(repository)
    data = wav(16000 * seconds)
    for sequence in range(count):
        repository.append(record.capture_id, sequence, data)
    fresh = SQLiteCaptureRepository(repository.path)
    assert fresh.load(record.capture_id).total_samples == 16000 * 7200
    assert fresh.audio(record.capture_id, count - 1) == data
    if count < 720:
        with pytest.raises(SessionQuota):
            fresh.append(record.capture_id, count, data)
    else:
        with pytest.raises(ValueError):
            fresh.append(record.capture_id, count, data)
    ended = fresh.close(record.capture_id, CloseCapture(expected_chunks=count, state="completed"))
    assert fresh.transcript_index(record.capture_id, 'en').chunk_count == count
    assert fresh.translation_index(record.capture_id, 'en').chunk_count == count
    assert len(fresh.summary_index(record.capture_id, 'en').entries) == count // 4
    assert fresh.append(record.capture_id, count - 1, data) == ended

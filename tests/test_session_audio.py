import hashlib
import io
import sqlite3
import wave
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from test_sessions import client as session_client
from test_sessions import request

from lecture_copilot.asr.models import AudioSource
from lecture_copilot.sessions.audio import MAX_AUDIO_BYTES
from lecture_copilot.sessions.models import RenameSession, SaveSession, SessionBundle
from lecture_copilot.sessions.repository import (
    SessionNotFound,
    SessionQuota,
    SQLiteSessionRepository,
)

client = session_client


def audio_bytes():
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 800)
    return output.getvalue()


def save_archive(repo, data):
    original = request()
    source = original.bundle.source_transcript.model_copy(deep=True)
    source.source = AudioSource(
        filename="课堂原音频.wav", size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest()
    )
    return repo.save(
        SaveSession(
            session_id=uuid4(),
            title="Audio archive",
            bundle=SessionBundle(source_transcript=source),
        )
    )


def upload(api, identifier, data, version=1):
    return api.post(
        f"/api/v1/sessions/{identifier}/audio",
        files={"file": ("renamed.wav", data, "application/octet-stream")},
        data={"expected_version": str(version)},
    )


def test_audio_roundtrip_restart_rename_retry_and_atomic_delete(client):
    api, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    path = f"/api/v1/sessions/{saved.session_id}/audio"
    empty = api.get(path + "/info")
    assert empty.status_code == 200 and not empty.json()["stored"]
    assert api.get(path).status_code == 404
    result = upload(api, saved.session_id, data)
    assert result.status_code == 200 and result.json()["stored"]
    assert result.json()["source"] == saved.bundle.source_transcript.source.model_dump()
    assert result.json()["media_type"] == "audio/wav"
    assert repo.load(saved.session_id) == saved  # The JSON record/version is unchanged.
    reopened = SQLiteSessionRepository(repo.path)
    assert reopened.load_audio(saved.session_id)[1] == data
    raw = api.get(path)
    assert raw.status_code == 200 and raw.content == data
    assert raw.headers["content-type"] == "audio/wav"
    assert raw.headers["cache-control"] == "no-store"
    assert raw.headers["x-content-type-options"] == "nosniff"
    assert str(saved.session_id) in raw.headers["content-disposition"]
    repo.change(saved.session_id, 1, RenameSession(title="Renamed", expected_version=1))
    assert upload(api, saved.session_id, data).json() == result.json()
    assert api.delete(f"/api/v1/sessions/{saved.session_id}?expected_version=1").status_code == 409
    assert reopened.load_audio(saved.session_id)[1] == data
    assert api.delete(f"/api/v1/sessions/{saved.session_id}?expected_version=2").status_code == 204
    assert api.get(path).status_code == 404
    assert upload(api, saved.session_id, data).status_code == 404
    with sqlite3.connect(repo.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_audio").fetchone()[0] == 0
    assert repo.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("kind", ["size", "hash", "container", "version", "oversize", "empty"])
def test_invalid_audio_never_replaces_or_creates_attachment(client, kind):
    api, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    wrong, version = data, 1
    expected = 422
    if kind == "size":
        wrong += b"PRIVATE"
    elif kind == "hash":
        wrong = data[:-1] + b"1"
    elif kind == "container":
        wrong = b"PRIVATE unsupported"
        saved = save_archive(repo, wrong)
    elif kind == "version":
        version, expected = 2, 409
    elif kind == "oversize":
        wrong, expected = b" " * (MAX_AUDIO_BYTES + 1), 413
    elif kind == "empty":
        wrong, expected = b"", 422
    response = upload(api, saved.session_id, wrong, version)
    assert response.status_code == expected
    assert response.headers["cache-control"] == "no-store" and "PRIVATE" not in response.text
    assert not repo.audio_info(saved.session_id).stored
    assert repo.load(saved.session_id) == saved
    if kind in {"size", "hash"}:
        assert upload(api, saved.session_id, data).status_code == 200
        assert upload(api, saved.session_id, wrong).status_code == 422
        assert repo.load_audio(saved.session_id)[1] == data


@pytest.mark.parametrize(
    "column,value",
    [("data", b"bad"), ("sha256", "a" * 64), ("size_bytes", 1), ("media_type", "text/html")],
)
def test_corrupt_audio_is_never_served_or_silently_overwritten(client, column, value):
    api, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    repo.save_audio(saved.session_id, 1, data)
    with sqlite3.connect(repo.path) as connection:
        connection.execute(
            f"UPDATE session_audio SET {column}=? WHERE session_id=?",
            (value, str(saved.session_id)),
        )
    path = f"/api/v1/sessions/{saved.session_id}/audio"
    result = api.get(path)
    assert result.status_code == 500 and result.headers["cache-control"] == "no-store"
    assert upload(api, saved.session_id, data).status_code == 500
    assert repo.load(saved.session_id) == saved  # Text can still be recovered/exported.


def test_same_size_corruption_is_detected_before_byte_response(client):
    api, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    repo.save_audio(saved.session_id, 1, data)
    with sqlite3.connect(repo.path) as connection:
        connection.execute("UPDATE session_audio SET data=?", (data[:-1] + b"1",))
    assert repo.audio_info(saved.session_id).stored  # Info checks metadata, not blob hashes.
    assert api.get(f"/api/v1/sessions/{saved.session_id}/audio").status_code == 500
    assert upload(api, saved.session_id, data).status_code == 500


def test_concurrent_quota_is_transactional_and_delete_releases_capacity(client, monkeypatch):
    _, repo, _ = client
    data = audio_bytes()
    first, second = save_archive(repo, data), save_archive(repo, data)
    monkeypatch.setattr("lecture_copilot.sessions.repository.MAX_AUDIO_STORAGE_BYTES", len(data))

    def save(identifier):
        try:
            repo.save_audio(identifier, 1, data)
            return True
        except SessionQuota:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, [first.session_id, second.session_id]))
    assert sum(results) == 1
    winner, loser = (first, second) if results[0] else (second, first)
    assert repo.save_audio(winner.session_id, 1, data).stored  # Retry works at quota.
    repo.change(winner.session_id, 1)
    assert repo.save_audio(loser.session_id, 1, data).stored
    with pytest.raises(SessionNotFound):
        repo.save_audio(winner.session_id, 1, data)


def test_additive_schema_preserves_existing_archive_database(client):
    api, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    with sqlite3.connect(repo.path) as connection:
        connection.execute("DROP TABLE session_audio")
    assert SQLiteSessionRepository(repo.path).load(saved.session_id) == saved
    assert upload(api, saved.session_id, data).status_code == 200
    assert repo.load_audio(saved.session_id)[1] == data


def test_audio_save_racing_archive_deletion_cannot_leave_or_resurrect_attachment(client):
    from threading import Barrier

    _, repo, _ = client
    data = audio_bytes()
    saved = save_archive(repo, data)
    barrier = Barrier(2)

    def save():
        barrier.wait(timeout=5)
        try:
            repo.save_audio(saved.session_id, 1, data)
        except SessionNotFound:
            pass

    def delete():
        barrier.wait(timeout=5)
        repo.change(saved.session_id, 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save), pool.submit(delete)]
        for future in futures:
            future.result(timeout=10)
    with pytest.raises(SessionNotFound):
        repo.load_audio(saved.session_id)
    with sqlite3.connect(repo.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_audio").fetchone()[0] == 0


def test_quota_counts_actual_blob_bytes_even_if_summary_size_is_corrupt(client, monkeypatch):
    _, repo, _ = client
    data = audio_bytes()
    first, second = save_archive(repo, data), save_archive(repo, data)
    repo.save_audio(first.session_id, 1, data)
    with sqlite3.connect(repo.path) as connection:
        connection.execute("UPDATE session_audio SET size_bytes=-1000")
    monkeypatch.setattr("lecture_copilot.sessions.repository.MAX_AUDIO_STORAGE_BYTES", len(data))
    with pytest.raises(SessionQuota):
        repo.save_audio(second.session_id, 1, data)
    assert not repo.audio_info(second.session_id).stored

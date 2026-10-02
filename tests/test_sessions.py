import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_course_links import record_and_request
from test_notes import transcript

from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.api.sessions import get_session_repository
from lecture_copilot.courses.models import ReviewRequest
from lecture_copilot.courses.repository import SQLiteCourseRepository
from lecture_copilot.main import app
from lecture_copilot.notes.course_links import link_course
from lecture_copilot.notes.models import NotesRequest
from lecture_copilot.notes.service import ExtractiveNotesService
from lecture_copilot.sessions.models import RenameSession, SaveSession, SessionBundle
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionNotFound,
    SQLiteSessionRepository,
)
from lecture_copilot.translation.models import TranslationResult, text_hash


def request():
    source = transcript()
    translation = TranslationResult(
        source_text=source.raw_text,
        source_sha256=text_hash(source.raw_text),
        translated_text="折旧是资产成本的分摊，不是现金支付。",
        chunks=[
            {
                "source_text": source.raw_text,
                "translated_text": "折旧是资产成本的分摊，不是现金支付。",
            }
        ],
        engine_version="test",
        model_sha256="b" * 64,
        tokenizer_sha256="c" * 64,
        inference_seconds=0.1,
    )
    notes = ExtractiveNotesService().extract(NotesRequest(transcript=source))
    return SaveSession(
        session_id=uuid4(),
        title="Accounting 中文 <img>",
        bundle=SessionBundle(
            source_transcript=source,
            translation=translation,
            notes=notes,
        ),
    )


@pytest.fixture
def client(tmp_path):
    repo = SQLiteSessionRepository(tmp_path / "sessions.sqlite3")
    courses = SQLiteCourseRepository(tmp_path / "courses.sqlite3")
    app.dependency_overrides[get_session_repository] = lambda: repo
    app.dependency_overrides[get_course_repository] = lambda: courses
    try:
        yield TestClient(app), repo, courses
    finally:
        app.dependency_overrides.pop(get_session_repository)
        app.dependency_overrides.pop(get_course_repository)


def test_full_roundtrip_restart_idempotent_retry_rename_and_delete(client):
    api, repo, _ = client
    original = request()
    payload = original.model_dump(mode="json")
    response = api.post("/api/v1/sessions", json=payload)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    saved = response.json()
    assert saved["bundle"] == payload["bundle"] and saved["version"] == 1
    reopened = SQLiteSessionRepository(repo.path).load(original.session_id)
    assert reopened.model_dump(mode="json") == saved
    assert repo.path.stat().st_mode & 0o777 == 0o600
    url = f"/api/v1/sessions/{original.session_id}"
    renamed = api.patch(url, json={"title": "New name", "expected_version": 1})
    assert renamed.status_code == 200 and renamed.json()["version"] == 2
    assert renamed.json()["bundle"] == payload["bundle"]
    assert api.post("/api/v1/sessions", json=payload).json() == renamed.json()
    assert api.delete(url + "?expected_version=1").status_code == 409
    assert api.patch(url, json={"title": "stale", "expected_version": 1}).status_code == 409
    assert api.delete(url + "?expected_version=2").status_code == 204
    assert api.get(url).status_code == 404
    assert (
        api.post("/api/v1/sessions", json=payload).status_code == 409
    )  # Never resurrect deleted data.
    assert api.get("/api/v1/sessions").json()["total"] == 0


@pytest.mark.parametrize(
    "kind",
    [
        "text",
        "hash",
        "translation",
        "time",
        "warning",
        "binding",
        "unknown",
        "unicode",
        "title",
        "size",
    ],
)
def test_mismatched_or_invalid_bundle_is_rejected_without_echo(client, kind):
    api, _, _ = client
    payload = request().model_dump(mode="json")
    bundle = payload["bundle"]
    if kind == "text":
        bundle["notes"]["highlights"][0]["text"] = "PRIVATE invented claim"
    if kind == "hash":
        bundle["notes"]["source_text_sha256"] = "d" * 64
    if kind == "translation":
        bundle["translation"]["source_text"] = "PRIVATE other lecture"
    if kind == "time":
        bundle["notes"]["highlights"][0]["end_seconds"] += 1
    if kind == "warning":
        bundle["notes"]["warnings"] = []
    if kind == "binding":
        bundle["source_transcript"]["source"]["sha256"] = "d" * 64
    if kind == "unknown":
        bundle["invented"] = "PRIVATE"
    if kind == "unicode":
        payload["title"] = "PRIVATE\ud800"
    if kind == "title":
        payload["title"] = "  "
    if kind == "size":
        bundle["source_transcript"]["source"]["filename"] = "PRIVATE" * 400000
    response = api.post(
        "/api/v1/sessions",
        content=json.dumps(payload),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store" and "PRIVATE" not in response.text
    assert api.get("/api/v1/sessions").json()["total"] == 0


def test_id_conflict_does_not_replace_original(client):
    api, repo, _ = client
    value = request()
    saved = repo.save(value)
    value.title = "different"
    assert api.post("/api/v1/sessions", json=value.model_dump(mode="json")).status_code == 409
    assert repo.load(value.session_id) == saved


def test_course_links_are_verified_once_and_preserved_after_course_review(client):
    api, repo, courses = client
    record, notes_request = record_and_request()
    saved = courses.save(record.original_pack)
    courses.review(
        saved.original_pack.course_id,
        ReviewRequest(
            expected_version=1,
            category="glossary",
            item_index=0,
            label="Depreciation",
            value="reviewed allocation",
        ),
    )
    notes = ExtractiveNotesService().extract(notes_request)
    notes.course_links = link_course(notes, record)
    value = SaveSession(
        session_id=uuid4(),
        title="Course evidence",
        bundle=SessionBundle(source_transcript=notes_request.transcript, notes=notes),
    )
    payload = value.model_dump(mode="json")
    assert api.post("/api/v1/sessions", json=payload).status_code == 200
    courses.review(
        saved.original_pack.course_id,
        ReviewRequest(
            expected_version=2,
            category="glossary",
            item_index=0,
            label="Changed",
            value="Changed",
        ),
    )
    # Retry of the same immutable creation succeeds after review, without relinking.
    assert api.post("/api/v1/sessions", json=payload).status_code == 200
    assert repo.load(value.session_id).bundle.notes.course_links == notes.course_links
    payload["session_id"] = str(uuid4())
    assert api.post("/api/v1/sessions", json=payload).status_code == 409
    payload["bundle"]["notes"] = None
    assert api.post("/api/v1/sessions", json=payload).status_code == 200


def test_fabricated_course_quote_cannot_be_saved(client):
    api, _, courses = client
    record, nr = record_and_request()
    courses.save(record.original_pack)
    courses.review(
        record.original_pack.course_id,
        ReviewRequest(
            expected_version=1,
            category="glossary",
            item_index=0,
            label="Depreciation",
            value="reviewed allocation",
        ),
    )
    notes = ExtractiveNotesService().extract(nr)
    notes.course_links = link_course(notes, record)
    notes.course_links.segments[0].matches[0].value = "fabricated knowledge"
    payload = SaveSession(
        session_id=uuid4(),
        title="Test",
        bundle=SessionBundle(source_transcript=nr.transcript, notes=notes),
    ).model_dump(mode="json")
    assert api.post("/api/v1/sessions", json=payload).status_code == 422


def test_search_is_literal_paginated_and_excludes_private_body(client):
    api, repo, _ = client
    for title in ("Tax 100%", "tax_2026", "折旧", "Other"):
        value = request()
        value.title = title
        repo.save(value)
    assert api.get("/api/v1/sessions?q=tax&limit=1").json()["total"] == 2
    one = api.get("/api/v1/sessions?q=tax&limit=1").json()["items"][0]
    two = api.get("/api/v1/sessions?q=tax&limit=1&offset=1").json()["items"][0]
    assert one["session_id"] != two["session_id"]
    assert api.get("/api/v1/sessions", params={"q": "%"}).json()["total"] == 1
    assert api.get("/api/v1/sessions", params={"q": "_"}).json()["total"] == 1
    assert api.get("/api/v1/sessions", params={"q": "折旧"}).json()["total"] == 1
    assert api.get("/api/v1/sessions", params={"q": "' OR 1=1 --"}).json()["total"] == 0
    assert "Depreciation" not in api.get("/api/v1/sessions").text
    for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}, {"q": "x" * 201}):
        assert api.get("/api/v1/sessions", params=params).status_code == 422


def test_quotas_rollback_failed_insert_and_rename(client, monkeypatch):
    from lecture_copilot.sessions import repository

    api, repo, _ = client
    value = request()
    saved = repo.save(value)
    monkeypatch.setattr(repository, "MAX_SESSIONS", 1)
    assert api.post("/api/v1/sessions", json=request().model_dump(mode="json")).status_code == 413
    monkeypatch.setattr(repository, "MAX_STORAGE_BYTES", 1)
    url = f"/api/v1/sessions/{value.session_id}"
    assert api.patch(url, json={"title": "bigger", "expected_version": 1}).status_code == 413
    assert repo.load(value.session_id) == saved
    assert api.delete(url + "?expected_version=1").status_code == 204


def test_checksum_corruption_and_storage_error_fail_closed(client, monkeypatch):
    api, repo, _ = client
    value = request()
    repo.save(value)
    with sqlite3.connect(repo.path) as db:
        db.execute("UPDATE sessions SET record=?", (b"PRIVATE corrupted",))
    response = api.get(f"/api/v1/sessions/{value.session_id}")
    assert response.status_code == 500 and "PRIVATE" not in response.text
    assert response.headers["cache-control"] == "no-store"

    def broken():
        raise sqlite3.OperationalError("PRIVATE path")

    monkeypatch.setattr(repo, "_connect", broken)
    response = api.get("/api/v1/sessions")
    assert response.status_code == 503 and "PRIVATE" not in response.text


def test_concurrent_retries_and_version_changes_are_atomic(tmp_path):
    repo = SQLiteSessionRepository(tmp_path / "sessions.sqlite3")
    value = request()
    # Initialize schema before the contention test.
    repo.list("", 20, 0)
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda _: repo.save(value), range(8)))
    assert all(r == records[0] for r in records) and repo.list("", 20, 0).total == 1

    def rename(index):
        try:
            return repo.change(
                value.session_id, 1, RenameSession(title=str(index), expected_version=1)
            ).version
        except SessionConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(rename, range(4)))
    assert results.count(2) == 1 and results.count("conflict") == 3


def test_repository_revalidates_mutable_inputs_before_writing(tmp_path):
    value = request()
    value.bundle.notes.highlights[0].text = "invented"
    repo = SQLiteSessionRepository(tmp_path / "sessions.sqlite3")
    with pytest.raises(ValidationError):
        repo.save(value)
    with pytest.raises(SessionNotFound):
        repo.load(value.session_id)


def test_swapped_record_identity_fails_even_with_matching_checksum(client):
    api, repo, _ = client
    first, second = request(), request()
    repo.save(first)
    repo.save(second)
    with sqlite3.connect(repo.path) as db:
        row = db.execute(
            "SELECT record,record_sha FROM sessions WHERE id=?", (str(second.session_id),)
        ).fetchone()
        db.execute(
            "UPDATE sessions SET record=?,record_sha=? WHERE id=?", (*row, str(first.session_id))
        )
    assert api.get(f"/api/v1/sessions/{first.session_id}").status_code == 500


def test_recovery_audit_and_silent_transcript_roundtrip(client):
    from lecture_copilot.asr.models import TimestampRecovery

    api, repo, _ = client
    value = request()
    value.bundle.source_transcript.timestamp_recovery = TimestampRecovery(
        original_segments=[
            {"start_seconds": 0, "end_seconds": 32, "text": " rejected native output"}
        ],
        original_raw_text=" rejected native output",
    )
    value.bundle.notes = ExtractiveNotesService().extract(
        NotesRequest(transcript=value.bundle.source_transcript)
    )
    assert api.post("/api/v1/sessions", json=value.model_dump(mode="json")).status_code == 200
    assert (
        repo.load(value.session_id).bundle.source_transcript.timestamp_recovery
        == value.bundle.source_transcript.timestamp_recovery
    )
    value = request()
    value.bundle.translation = None
    value.bundle.notes = None
    value.bundle.source_transcript.raw_text = ""
    value.bundle.source_transcript.segments = []
    assert api.post("/api/v1/sessions", json=value.model_dump(mode="json")).status_code == 200
    assert repo.load(value.session_id).bundle.source_transcript.raw_text == ""

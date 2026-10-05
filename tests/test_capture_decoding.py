"""Persisted course choices must survive restarts without mixing decode recipes."""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_asr_hints import recipe
from test_capture import wav
from test_capture_transcripts import FakeASR, closed_capture, repository  # noqa: F401
from test_courses import pack, review

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout
from lecture_copilot.capture.models import CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.courses.repository import SQLiteCourseRepository
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionNotFound


class HintASR(FakeASR):
    def __init__(self):
        super().__init__(); self.hints = []

    def transcribe(self, *args, decoding_hints=None):
        result = super().transcribe(*args)
        self.hints.append(decoding_hints)
        result.decoding_hints = decoding_hints
        return result


def test_pinned_recipe_restart_resume_language_isolation_and_export(repository):  # noqa: F811
    capture = closed_capture(repository, 3)
    hints = recipe()
    saved = repository.bind_decoding(capture.capture_id, hints)
    assert saved.decoding_hints == hints
    assert repository.bind_decoding(capture.capture_id, hints) == saved
    service = HintASR()
    first = transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.load(capture.capture_id) == saved
    assert transcribe_chunk(restarted, service, capture.capture_id, 0, "en") == first
    second = transcribe_chunk(restarted, service, capture.capture_id, 1, "en")
    assert first.result.decoding_hints == second.result.decoding_hints == hints
    assert service.hints == [hints, hints]
    auto = transcribe_chunk(restarted, service, capture.capture_id, 0, "auto")
    assert auto.result.decoding_hints is None and service.hints[-1] is None
    progress = restarted.transcript_index(capture.capture_id, "en")
    assert progress.decoding_locked and progress.decoding_hints == hints
    exported = json.loads(restarted.export_transcripts(capture.capture_id, "en", "json"))
    assert exported["capture"]["decoding_hints"] == hints.model_dump(mode="json")
    assert exported["transcripts"][2] is None
    assert all(r["result"]["decoding_hints"] == hints.model_dump(mode="json") for r in exported["transcripts"][:2])
    assert first.result.course is None and first.result.corrected_text is None


def test_choice_is_locked_before_failed_default_decode(repository):  # noqa: F811
    capture = closed_capture(repository)
    class Failed(FakeASR):
        def transcribe(self, *args):
            raise ASRTimeout("private diagnostic")
    with pytest.raises(ASRTimeout):
        transcribe_chunk(repository, Failed(), capture.capture_id, 0, "en")
    assert repository.transcript_index(capture.capture_id, "en").completed == []
    assert repository.transcript_index(capture.capture_id, "en").decoding_locked
    with pytest.raises(SessionConflict):
        repository.bind_decoding(capture.capture_id, recipe())
    completed = transcribe_chunk(repository, HintASR(), capture.capture_id, 0, "en")
    assert completed.result.decoding_hints is None


def test_legacy_baseline_receipt_blocks_binding_without_rewrite(repository):  # noqa: F811
    capture = closed_capture(repository)
    first = transcribe_chunk(repository, HintASR(), capture.capture_id, 0, "en")
    with sqlite3.connect(repository.path) as connection:
        connection.execute("DELETE FROM capture_decoding")
        data = first.result.model_dump()
        data.pop("decoding_hints")
        encoded = json.dumps(data, separators=(",", ":")).encode()
        connection.execute("UPDATE capture_transcripts SET data=?,result_sha256=?",
                           (encoded, hashlib.sha256(encoded).hexdigest()))
    with pytest.raises(SessionConflict):
        repository.bind_decoding(capture.capture_id, recipe())
    assert repository.transcript(capture.capture_id, 0, "en").result.decoding_hints is None
    assert transcribe_chunk(repository, HintASR(), capture.capture_id, 1, "en").result.decoding_hints is None


@pytest.mark.parametrize("variant", ["missing", "different", "unexpected"])
def test_worker_recipe_mismatch_cannot_create_saved_evidence(repository, variant):  # noqa: F811
    capture = closed_capture(repository)
    hints = recipe()
    if variant != "unexpected":
        repository.bind_decoding(capture.capture_id, hints)
    class Wrong(HintASR):
        def transcribe(self, *args, **kwargs):
            result = super().transcribe(*args, **kwargs)
            result.decoding_hints = None if variant == "missing" else recipe("other")
            return result
    with pytest.raises(ASRFailed):
        transcribe_chunk(repository, Wrong(), capture.capture_id, 0, "en")
    assert repository.transcript(capture.capture_id, 0, "en") is None


@pytest.mark.parametrize("corruption", ["checksum", "oversize", "recipe", "missing", "swapped"])
def test_corrupt_or_lost_plan_blocks_read_and_inference(repository, corruption):  # noqa: F811
    capture = closed_capture(repository)
    repository.bind_decoding(capture.capture_id, recipe())
    transcribe_chunk(repository, HintASR(), capture.capture_id, 0, "en")
    with sqlite3.connect(repository.path) as connection:
        if corruption == "missing":
            connection.execute("DELETE FROM capture_decoding")
        else:
            data = (b"x" * 16385 if corruption == "oversize" else b"{}" if corruption == "recipe"
                    else recipe("swapped").model_dump_json().encode())
            checksum = "0" * 64 if corruption == "checksum" else hashlib.sha256(data).hexdigest()
            connection.execute("UPDATE capture_decoding SET data=?,sha256=?", (data, checksum))
    with pytest.raises(SessionCorrupt):
        repository.transcript(capture.capture_id, 0, "en")
    service = HintASR()
    with pytest.raises(SessionCorrupt):
        transcribe_chunk(repository, service, capture.capture_id, 1, "en")
    assert service.calls == []
    with pytest.raises(SessionCorrupt):
        repository.export_transcripts(capture.capture_id, "en", "json")


def test_bind_vs_default_attempt_race_never_mixes_chunks(repository):  # noqa: F811
    for _ in range(5):
        capture = closed_capture(repository)
        hints, service = recipe(), HintASR()
        def bind(capture=capture, hints=hints):
            try:
                return repository.bind_decoding(capture.capture_id, hints)
            except SessionConflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            bound = pool.submit(bind)
            decoded = pool.submit(transcribe_chunk, repository, service, capture.capture_id, 0, "en")
            bound.result(); first = decoded.result()
        second = transcribe_chunk(repository, service, capture.capture_id, 1, "en")
        assert first.result.decoding_hints == second.result.decoding_hints == repository.load(capture.capture_id).decoding_hints


def test_deletion_cascades_recipe_and_cannot_recreate_capture(repository):  # noqa: F811
    capture = closed_capture(repository)
    repository.bind_decoding(capture.capture_id, recipe())
    class Delete(HintASR):
        def transcribe(self, *args, **kwargs):
            output = super().transcribe(*args, **kwargs)
            repository.delete(capture.capture_id, 2)
            return output
    with pytest.raises(SessionNotFound):
        transcribe_chunk(repository, Delete(), capture.capture_id, 0, "en")
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute("SELECT count(*) FROM capture_decoding").fetchone()[0] == 0
    with pytest.raises(SessionNotFound):
        repository.bind_decoding(capture.capture_id, recipe())


def test_open_or_empty_capture_cannot_bind_hints(repository):  # noqa: F811
    capture = repository.create(CreateCapture(capture_id=uuid4(), title="open"))
    repository.append(capture.capture_id, 0, wav())
    with pytest.raises(SessionConflict):
        repository.bind_decoding(capture.capture_id, recipe())


def test_api_course_version_confirmation_pinning_and_deleted_course_resume(repository, tmp_path):  # noqa: F811
    course_store = SQLiteCourseRepository(tmp_path / "courses.sqlite3")
    service = HintASR()
    capture = closed_capture(repository)
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_course_repository] = lambda: course_store
    app.dependency_overrides[get_transcription_service] = lambda: service
    try:
        with TestClient(app) as client:
            data = pack(client); course_id = data["course_id"]
            client.post("/api/v1/courses", json=data)
            url = f"/api/v1/captures/{capture.capture_id}/decoding-hints"
            assert client.post(url, json={"course_id": course_id, "course_version": 1}).status_code == 422
            client.patch(f"/api/v1/courses/{course_id}/reviews", json=review())
            assert client.post(url, json={"course_id": course_id, "course_version": 1}).status_code == 409
            response = client.post(url, json={"course_id": course_id, "course_version": 2})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            hints = response.json()["decoding_hints"]
            first = client.post(f"/api/v1/captures/{capture.capture_id}/chunks/0/transcript", json={"language": "en"})
            assert first.status_code == 200 and first.json()["result"]["decoding_hints"] == hints
            client.patch(f"/api/v1/courses/{course_id}/reviews", json=review(2))
            assert client.post(url, json={"course_id": course_id, "course_version": 3}).status_code == 409
            # Recognition resumes from the immutable recipe without reading the course DB.
            with sqlite3.connect(course_store.path) as connection:
                connection.execute("DELETE FROM courses")
            second = client.post(f"/api/v1/captures/{capture.capture_id}/chunks/1/transcript", json={"language": "en"})
            assert second.status_code == 200 and second.json()["result"]["decoding_hints"] == hints
    finally:
        app.dependency_overrides.clear()

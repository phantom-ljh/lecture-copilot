import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture import wav

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import (
    ASRFailed,
    ASRTimeout,
    ASRUnavailable,
    AudioError,
    inspect_audio,
)
from lecture_copilot.asr.models import (
    CourseBinding,
    TimestampRecovery,
    TranscriptionResult,
    TranscriptSegment,
)
from lecture_copilot.capture import repository as storage_module
from lecture_copilot.capture.models import CloseCapture, CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.transcripts import audio_filename
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)


class FakeASR:
    def __init__(self):
        self.calls = []

    def transcribe(self, filename, data, language):
        self.calls.append((filename, hashlib.sha256(data).hexdigest(), language))
        source, _ = inspect_audio(filename, data)
        return TranscriptionResult(source=source, engine="synthetic", model_name="fixture",
                                   language="en" if language == "auto" else language,
                                   duration_seconds=(len(data) - 44) / 32000, inference_seconds=0,
                                   segments=[TranscriptSegment(start_seconds=0, end_seconds=0.05,
                                                               text=" original text ")],
                                   raw_text=" original text ")


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / "sessions.sqlite3")


def closed_capture(repository, count=2):
    record = repository.create(CreateCapture(capture_id=uuid4(), title="ASR fixture"))
    for sequence in range(count):
        repository.append(record.capture_id, sequence, wav(1600 + sequence, value=123 + sequence))
    return repository.close(record.capture_id, CloseCapture(expected_chunks=count, state="interrupted"))


def test_durable_results_bind_exact_source_position_language_and_never_redecode(repository):
    capture = closed_capture(repository)
    service = FakeASR()
    first = transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    second = transcribe_chunk(repository, service, capture.capture_id, 1, "en")
    assert first.result.raw_text == " original text " and first.result.corrected_text is None
    assert second.start_sample == 1600 and second.sample_count == 1601
    assert first.result.source.sha256 == capture.chunks[0].sha256
    assert first.result.source.filename == audio_filename(capture.capture_id, 0)
    assert first.result.course is None
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.transcript(capture.capture_id, 0, "en") == first
    assert transcribe_chunk(restarted, service, capture.capture_id, 0, "en") == first
    assert len(service.calls) == 2
    assert restarted.transcript(capture.capture_id, 0, "zh") is None
    chinese = transcribe_chunk(restarted, service, capture.capture_id, 0, "zh")
    assert chinese.requested_language == "zh" and chinese.result.language == "zh"
    assert transcribe_chunk(restarted, service, capture.capture_id, 0, "auto").result.language == "en"
    progress = restarted.transcript_index(capture.capture_id, "en")
    assert [item.sequence for item in progress.completed] == [0, 1]


def test_open_capture_cannot_be_transcribed_or_saved(repository):
    capture = repository.create(CreateCapture(capture_id=uuid4(), title="still recording"))
    repository.append(capture.capture_id, 0, wav())
    service = FakeASR()
    with pytest.raises(SessionConflict):
        transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    assert service.calls == []


@pytest.mark.parametrize("field,value", [
    ("duration_seconds", 0.2), ("language", "zh"), ("raw_text", "changed"),
])
def test_provider_mismatches_never_persist(repository, field, value):
    capture = closed_capture(repository)
    class Invalid(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            setattr(result, field, value)
            return result
    with pytest.raises(ASRFailed):
        transcribe_chunk(repository, Invalid(), capture.capture_id, 0, "en")
    assert repository.transcript(capture.capture_id, 0, "en") is None


def test_wrong_source_hash_and_course_evidence_rejected(repository):
    capture = closed_capture(repository)
    result = FakeASR().transcribe(audio_filename(capture.capture_id, 0), wav(), "en")
    result.source.sha256 = "a" * 64
    with pytest.raises(ValueError):
        repository.save_transcript(capture.capture_id, 0, "en", result)
    result.source.sha256 = capture.chunks[0].sha256
    result.course = CourseBinding(course_id=uuid4(), course_version=1, course_name="fixture",
                                  content_fingerprint="fixture")
    with pytest.raises(ValueError):
        repository.save_transcript(capture.capture_id, 0, "en", result)
    assert repository.transcript_index(capture.capture_id, "en").completed == []


def test_first_committed_result_wins_concurrent_provider_variants(repository):
    capture = closed_capture(repository)
    first = FakeASR().transcribe(audio_filename(capture.capture_id, 0), wav(), "en")
    second = first.model_copy(deep=True)
    second.engine = "other fixture"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda result: repository.save_transcript(
            capture.capture_id, 0, "en", result), [first, second]))
    assert results[0] == results[1]
    assert repository.transcript_index(capture.capture_id, "en").completed[0].result_sha256 == results[0].result_sha256


def test_quota_identical_retry_and_cascaded_deletion(repository, monkeypatch):
    capture = closed_capture(repository)
    service = FakeASR()
    result = service.transcribe(audio_filename(capture.capture_id, 0), wav(), "en")
    monkeypatch.setattr(storage_module, "MAX_TRANSCRIPT_STORAGE_BYTES", len(result.model_dump_json().encode()))
    saved = repository.save_transcript(capture.capture_id, 0, "en", result)
    assert repository.save_transcript(capture.capture_id, 0, "en", result) == saved
    with pytest.raises(SessionQuota):
        transcribe_chunk(repository, service, capture.capture_id, 1, "en")
    repository.delete(capture.capture_id, 2)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute("SELECT count(*) FROM capture_transcripts").fetchone()[0] == 0


def test_delete_during_inference_cannot_resurrect_audio_or_text(repository):
    capture = closed_capture(repository)
    class DeleteDuringASR(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            repository.delete(capture.capture_id, 2)
            return result
    with pytest.raises(SessionNotFound):
        transcribe_chunk(repository, DeleteDuringASR(), capture.capture_id, 0, "en")
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute("SELECT count(*) FROM capture_transcripts").fetchone()[0] == 0


@pytest.mark.parametrize("sql,values", [
    ("UPDATE capture_transcripts SET data=?", (b"corrupt",)),
    ("UPDATE capture_transcripts SET result_sha256=?", ("a" * 64,)),
    ("UPDATE capture_transcripts SET data=?", ("x" * 600,)),
    ("UPDATE capture_transcripts SET data=?", (b"x" * (2 * 1024 * 1024 + 1),)),
])
def test_corruption_fails_closed_and_cannot_be_overwritten(repository, sql, values):
    capture = closed_capture(repository)
    service = FakeASR()
    transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    with sqlite3.connect(repository.path) as connection:
        connection.execute(sql, values)
    with pytest.raises(SessionCorrupt):
        repository.transcript(capture.capture_id, 0, "en")
    with pytest.raises(SessionCorrupt):
        transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    assert len(service.calls) == 1


@pytest.mark.parametrize("error,status", [
    (ASRUnavailable, 503), (ASRTimeout, 504), (ASRFailed, 502), (AudioError, 422),
])
def test_private_api_failures_leave_audio_intact(repository, error, status):
    capture = closed_capture(repository)
    class Failing:
        def transcribe(self, *args):
            raise error("private input must not leak")
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_transcription_service] = lambda: Failing()
    try:
        with TestClient(app) as client:
            path = f"/api/v1/captures/{capture.capture_id}/chunks/0/transcript"
            response = client.post(path, json={"language": "en"})
            assert response.status_code == status
            assert "private input" not in response.text
            assert response.headers["cache-control"] == "no-store"
            assert repository.audio(capture.capture_id, 0) == wav()
            assert repository.transcript(capture.capture_id, 0, "en") is None
    finally:
        app.dependency_overrides.clear()


def test_api_caches_retries_restarts_and_separates_language(repository):
    capture = closed_capture(repository)
    service = FakeASR()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_transcription_service] = lambda: service
    try:
        with TestClient(app) as client:
            path = f"/api/v1/captures/{capture.capture_id}/chunks/0/transcript"
            assert client.get(path).status_code == 404
            first = client.post(path, json={"language": "en"})
            assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
            assert client.post(path, json={"language": "en"}).json() == first.json()
            assert client.get(path).json() == first.json()
            assert client.post(path, json={"language": "auto"}).status_code == 200
            assert len(service.calls) == 2
            assert client.get(path + "?language=invalid").status_code == 422
            assert client.post(path, json={"language": "en", "replace": True}).status_code == 422
            index = client.get(f"/api/v1/captures/{capture.capture_id}/transcripts").json()
            assert len(index["completed"]) == 1 and "result" not in index["completed"][0]
            # Cached evidence remains available when the model is subsequently unavailable.
            service.transcribe = lambda *_: (_ for _ in ()).throw(ASRUnavailable())
            assert client.post(path, json={"language": "en"}).json() == first.json()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_duplicate_requests_and_short_recorder_share_one_asr_slot(repository):
    import asyncio
    import time

    import httpx

    capture = closed_capture(repository)
    class SlowASR(FakeASR):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.maximum = 0

        def transcribe(self, *args):
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            try:
                time.sleep(0.05)
                return super().transcribe(*args)
            finally:
                self.active -= 1
    service = SlowASR()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_transcription_service] = lambda: service
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            path = f"/api/v1/captures/{capture.capture_id}/chunks/0/transcript"
            first, second, short = await asyncio.gather(
                client.post(path, json={"language": "en"}),
                client.post(path, json={"language": "en"}),
                client.post("/api/v1/audio/transcribe", files={"file": ("short.wav", wav(), "audio/wav")},
                            data={"language": "en"}),
            )
            assert first.status_code == second.status_code == short.status_code == 200
            assert first.json() == second.json()
            assert len(service.calls) == 2 and service.maximum == 1
    finally:
        app.dependency_overrides.clear()


def test_huge_result_rejected_before_persisting(repository):
    capture = closed_capture(repository)
    result = FakeASR().transcribe(audio_filename(capture.capture_id, 0), wav(), "en")
    result.engine = "x" * (2 * 1024 * 1024)
    with pytest.raises(SessionQuota):
        repository.save_transcript(capture.capture_id, 0, "en", result)
    assert repository.transcript_index(capture.capture_id, "en").completed == []


def test_timestamp_recovery_rejected_evidence_is_preserved_after_restart(repository):
    capture = closed_capture(repository)
    result = FakeASR().transcribe(audio_filename(capture.capture_id, 0), wav(), "en")
    result.timestamp_recovery = TimestampRecovery(
        original_segments=[TranscriptSegment(start_seconds=0, end_seconds=2, text=" rejected raw ")],
        original_raw_text=" rejected raw ")
    saved = repository.save_transcript(capture.capture_id, 0, "en", result)
    reopened = SQLiteCaptureRepository(repository.path).transcript(capture.capture_id, 0, "en")
    assert reopened == saved
    assert reopened.result.timestamp_recovery.original_raw_text == " rejected raw "
    assert reopened.result.timestamp_recovery.original_segments[0].end_seconds == 2
    assert reopened.result.raw_text == " original text "


def test_empty_speech_is_a_completed_cache_entry(repository):
    capture = closed_capture(repository)
    class EmptyASR(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            result.segments = []
            result.raw_text = ""
            return result
    service = EmptyASR()
    first = transcribe_chunk(repository, service, capture.capture_id, 0, "en")
    assert first.result.raw_text == "" and first.result.segments == []
    assert len(repository.transcript_index(capture.capture_id, "en").completed) == 1
    assert transcribe_chunk(repository, service, capture.capture_id, 0, "en") == first
    assert len(service.calls) == 1

"""Real spawned worker lifecycle tests with a deterministic replaceable provider."""

import os
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_transcription import wav_bytes

from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.asr.models import TranscriptionResult, TranscriptSegment
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.config import settings
from lecture_copilot.main import app


class CountingProvider:
    def __init__(self, model_path):
        with (model_path / "loads").open("a") as handle:
            handle.write("loaded\n")
        self.model_path = model_path

    def transcribe(self, audio, source, duration, language):
        with (self.model_path / "jobs").open("a") as handle:
            handle.write(str(audio.parent) + "\n")
        if language == "hang":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            time.sleep(60)  # Only the isolated child sleeps; the timeout must kill it.
        if language == "crash":
            os._exit(31)
        if language == "failed":
            raise RuntimeError("private diagnostic must not escape")
        if language == "unavailable":
            raise ASRUnavailable("private model path")
        if language == "unsupported":
            raise AudioError("unsupported language")
        if language == "wrong_source":
            source = source.model_copy(update={"size_bytes": 1})
        time.sleep(0.02)
        text = " " + source.filename
        return TranscriptionResult(
            source=source, engine="test", model_name="counting", language="en",
            duration_seconds=duration, inference_seconds=0.01,
            segments=[TranscriptSegment(start_seconds=0, end_seconds=duration, text=text)],
            raw_text=text,
        )


def counting_worker(connection, model_path):
    serve_worker(connection, model_path, CountingProvider)


def wrong_ack_worker(connection, model_path):
    connection.recv_bytes(2048)
    connection.send_bytes(b"wrong-request-id")
    connection.close()


def oversized_ack_worker(connection, model_path):
    connection.recv_bytes(2048)
    connection.send_bytes(b"x" * 65)
    connection.close()


def assert_temporary_audio_removed(model_path):
    for directory in (model_path / "jobs").read_text().splitlines():
        assert not Path(directory).exists()


def test_warm_model_reuse_raw_integrity_unsupported_language_and_serial_calls(tmp_path):
    service = WarmTranscriptionService(tmp_path, 10, worker_target=counting_worker)
    try:
        first = service.transcribe("first.wav", wav_bytes(), "en")
        process = service._process
        with pytest.raises(AudioError):
            service.transcribe("unsupported.wav", wav_bytes(), "unsupported")
        assert service._process is process
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda index: service.transcribe(f"clip-{index}.wav", wav_bytes(), "en"), range(8)
            ))
        assert (tmp_path / "loads").read_text().splitlines() == ["loaded"]
        assert first.raw_text == " first.wav"
        assert [item.raw_text for item in results] == [f" clip-{i}.wav" for i in range(8)]
        assert all(item.corrected_text is None for item in results)
        assert_temporary_audio_removed(tmp_path)
        assert process.is_alive()
    finally:
        service.close()
    assert service._process is None and service._connection is None
    # Process.close releases OS handles; a closed service must never resurrect a model.
    with pytest.raises(ValueError):
        process.is_alive()
    with pytest.raises(ASRUnavailable):
        service.transcribe("new.wav", wav_bytes(), "en")
    service.close()  # Idempotent shutdown.


@pytest.mark.parametrize(
    "failure,error", [("hang", ASRTimeout), ("crash", ASRFailed), ("failed", ASRFailed),
                       ("unavailable", ASRUnavailable), ("wrong_source", ASRFailed)]
)
def test_timeout_crash_invalid_result_and_provider_failure_rebuild_worker(tmp_path, failure, error):
    service = WarmTranscriptionService(tmp_path, 10, worker_target=counting_worker)
    try:
        service.transcribe("before.wav", wav_bytes(), "en")
        old_process = service._process
        service.timeout_seconds = 0.15 if failure == "hang" else 10
        with pytest.raises(error):
            service.transcribe("failure.wav", wav_bytes(), failure)
        assert service._process is None and service._connection is None
        with pytest.raises(ValueError):
            old_process.is_alive()
        service.timeout_seconds = 10
        output = service.transcribe("after.wav", wav_bytes(), "en")
        assert output.raw_text == " after.wav"
        assert (tmp_path / "loads").read_text().splitlines() == ["loaded", "loaded"]
        assert_temporary_audio_removed(tmp_path)
    finally:
        service.close()


@pytest.mark.parametrize("target", [wrong_ack_worker, oversized_ack_worker])
def test_private_acknowledgement_bounds_and_identity(tmp_path, target):
    service = WarmTranscriptionService(tmp_path, 10, worker_target=target)
    try:
        with pytest.raises(ASRFailed):
            service.transcribe("audio.wav", wav_bytes(), "en")
        assert service._process is None and service._connection is None
    finally:
        service.close()


def test_lazy_app_lifespan_shared_service_and_shutdown(tmp_path, monkeypatch):
    services = []

    def factory(model_path, timeout):
        service = WarmTranscriptionService(model_path, timeout, worker_target=counting_worker)
        services.append(service)
        return service

    monkeypatch.setattr(settings, "asr_model_path", tmp_path)
    monkeypatch.setattr(settings, "asr_reuse_worker", True)
    monkeypatch.setattr("lecture_copilot.main.WarmTranscriptionService", factory)
    for _ in range(2):
        with TestClient(app) as client:
            service = services[-1]
            assert service._process is None  # Startup/readiness must not load the model.
            for name in ("one.wav", "two.wav"):
                response = client.post("/api/v1/audio/transcribe", files={"file": (name, wav_bytes())})
                assert response.status_code == 200
                assert response.json()["raw_text"] == " " + name
                assert response.headers["cache-control"] == "no-store"
            process = service._process
        assert service._process is None
        with pytest.raises(ValueError):
            process.is_alive()
        assert app.state.transcription_service is None
    assert (tmp_path / "loads").read_text().splitlines() == ["loaded", "loaded"]
    assert_temporary_audio_removed(tmp_path)


def test_one_shot_escape_hatch_and_missing_lifespan(monkeypatch):
    monkeypatch.setattr(settings, "asr_reuse_worker", False)
    with TestClient(app):
        assert type(app.state.transcription_service) is IsolatedTranscriptionService
    with TestClient(app) as client:
        assert type(app.state.transcription_service) is IsolatedTranscriptionService
    # ASGI callers skipping lifecycle receive an explicit 503 instead of leaking unowned workers.
    client = TestClient(app)
    assert client.post(
        "/api/v1/audio/transcribe", files={"file": ("audio.wav", wav_bytes())}
    ).status_code == 503


@pytest.mark.skipif(
    not os.environ.get("LECTURE_COPILOT_ASR_SMOKE_MODEL"), reason="Optional local model smoke test"
)
def test_real_model_reused_across_requests(tmp_path):
    audio = tmp_path / "speech.wav"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
        "flite=text='Depreciation means allocation of asset cost.'", "-ar", "16000", str(audio),
    ], check=True)
    service = WarmTranscriptionService(Path(os.environ["LECTURE_COPILOT_ASR_SMOKE_MODEL"]))
    try:
        first = service.transcribe(audio.name, audio.read_bytes(), "en")
        process = service._process
        second = service.transcribe("second.wav", audio.read_bytes(), "en")
        assert service._process is process and process.is_alive()
        assert first.raw_text.strip() and second.raw_text == first.raw_text
        assert first.model_sha256 == second.model_sha256
        assert second.source.filename == "second.wav"
        assert first.source.sha256 == second.source.sha256
        assert second.corrected_text is None
    finally:
        service.close()


def test_unreaped_worker_cannot_spawn_a_replacement(tmp_path):
    class StuckProcess:
        def is_alive(self):
            return True

        def join(self, timeout):
            pass

        def terminate(self):
            pass

        def kill(self):
            pass

    service = WarmTranscriptionService(tmp_path)
    process = StuckProcess()
    service._process = process
    with pytest.raises(ASRFailed, match="reaped"):
        service._discard_worker()
    assert service._process is process and service._connection is None
    with pytest.raises(ASRFailed, match="reaped"):
        service._start_worker()
    service._process = None  # Test double has no actual OS process to clean up.
    service.close()

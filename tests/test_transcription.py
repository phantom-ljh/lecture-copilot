import io
import json
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import (
    ASRFailed,
    ASRTimeout,
    ASRUnavailable,
    AudioError,
    decode_audio,
    inspect_audio,
)
from lecture_copilot.asr.models import TranscriptionResult, TranscriptSegment
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.main import app


def wav_bytes(seconds=0.25):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(2)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(struct.pack("<hh", 100, -100) * int(seconds * 8000))
    return output.getvalue()


@pytest.mark.parametrize(
    "extension,format_name", [("wav", "wav"), ("webm", "matroska"), ("ogg", "ogg"), ("m4a", "mov")]
)
def test_real_decode_containers_to_bounded_mono_pcm(tmp_path, extension, format_name):
    source = tmp_path / "input.wav"
    source.write_bytes(wav_bytes())
    encoded = tmp_path / f"encoded.{extension}"
    if extension == "wav":
        encoded.write_bytes(source.read_bytes())
    else:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(source), str(encoded)],
            check=True,
        )
    _, detected = inspect_audio(encoded.name, encoded.read_bytes())
    assert detected == format_name
    duration = decode_audio(encoded, tmp_path / "decoded.wav", detected)
    assert duration == pytest.approx(0.25, abs=0.08)
    with wave.open(str(tmp_path / "decoded.wav")) as normalized:
        assert normalized.getnchannels() == 1
        assert normalized.getframerate() == 16000
        assert normalized.getsampwidth() == 2


def test_invalid_long_and_missing_decoder_inputs(tmp_path, monkeypatch):
    for name, data in [
        ("../input.wav", wav_bytes()),
        ("input.wav", b""),
        ("input.webm", wav_bytes()),
        ("input.wav", b"RIFF"),
        ("playlist.wav", b"#EXTM3U\nhttp://example.invalid/audio"),
    ]:
        with pytest.raises(AudioError):
            inspect_audio(name, data)
    source = tmp_path / "long.wav"
    source.write_bytes(wav_bytes(301))
    with pytest.raises(AudioError):
        decode_audio(source, tmp_path / "decoded.wav", "wav")
    source.write_bytes(b"RIFFxxxxWAVEbroken")
    with pytest.raises(AudioError):
        decode_audio(source, tmp_path / "decoded.wav", "wav")
    monkeypatch.setattr("lecture_copilot.asr.audio.shutil.which", lambda _: None)
    with pytest.raises(ASRUnavailable):
        decode_audio(source, tmp_path / "decoded.wav", "wav")


def result(source, duration=0.25):
    return TranscriptionResult(
        source=source,
        engine="test",
        model_name="fixture",
        language="en",
        duration_seconds=duration,
        inference_seconds=0.01,
        segments=[
            TranscriptSegment(start_seconds=0, end_seconds=duration, text=" Original speech.")
        ],
        raw_text=" Original speech.",
    )


def test_isolated_service_source_integrity_cleanup_and_timeout(tmp_path, monkeypatch):
    folders = []

    def run(command, **kwargs):
        folder = Path(command[-1])
        folders.append(folder)
        manifest = json.loads((folder / "manifest.json").read_text())
        from lecture_copilot.asr.models import AudioSource

        (folder / "result.json").write_text(
            result(AudioSource.model_validate(manifest["source"])).model_dump_json()
        )

    # Keep real FFmpeg decoding; replace only the ASR subprocess launch.
    original = subprocess.run
    monkeypatch.setattr(
        "lecture_copilot.asr.service.subprocess.run",
        lambda command, **kwargs: (
            original(command, **kwargs) if command[0].endswith("ffmpeg") else run(command, **kwargs)
        ),
    )
    service = IsolatedTranscriptionService(tmp_path)
    transcript = service.transcribe("audio.wav", wav_bytes(), "en")
    assert transcript.raw_text == " Original speech."
    assert transcript.corrected_text is None
    assert all(not folder.exists() for folder in folders)

    def timeout(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(
        "lecture_copilot.asr.service.subprocess.run",
        lambda command, **kwargs: (
            original(command, **kwargs)
            if command[0].endswith("ffmpeg")
            else timeout(command, **kwargs)
        ),
    )
    with pytest.raises(ASRTimeout):
        service.transcribe("audio.wav", wav_bytes(), "en")
    assert all(not folder.exists() for folder in folders)


def test_api_raw_text_and_errors(monkeypatch):
    class Service:
        error = None

        def transcribe(self, filename, content, language):
            if self.error:
                raise self.error
            source, _ = inspect_audio(filename, content)
            return result(source)

    service = Service()
    app.dependency_overrides[get_transcription_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/audio/transcribe", files={"file": ("audio.wav", wav_bytes())}
            )
            assert response.status_code == 200
            assert response.json()["raw_text"] == " Original speech."
            assert response.json()["corrected_text"] is None
            assert response.headers["cache-control"] == "no-store"
            for error, code in [
                (AudioError("bad audio"), 422),
                (ASRUnavailable("missing"), 503),
                (ASRTimeout("timeout"), 504),
                (ASRFailed("failed"), 502),
            ]:
                service.error = error
                assert (
                    client.post(
                        "/api/v1/audio/transcribe", files={"file": ("audio.wav", wav_bytes())}
                    ).status_code
                    == code
                )
            service.error = None
            assert (
                client.post(
                    "/api/v1/audio/transcribe",
                    files={"file": ("audio.wav", wav_bytes())},
                    data={"language": "unsupported"},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/v1/audio/transcribe",
                    files={"file": ("audio.wav", wav_bytes())},
                    data={"course_version": 1},
                ).status_code
                == 422
            )
    finally:
        app.dependency_overrides.pop(get_transcription_service)


def test_provider_contract_uses_local_model_and_preserves_raw_text(tmp_path, monkeypatch):
    for name in ("model.bin", "config.json", "tokenizer.json"):
        (tmp_path / name).write_bytes(b"")
    options = {}

    class Model:
        supported_languages = ("en",)

        def __init__(self, path, **kwargs):
            options.update(kwargs)

        def transcribe(self, samples, **kwargs):
            options.update(kwargs)
            return iter([SimpleNamespace(start=0, end=0.25, text=" Raw words.")]), SimpleNamespace(
                language="en"
            )

    monkeypatch.setattr("lecture_copilot.asr.provider.version", lambda _: "test")
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 4000)
    source, _ = inspect_audio("audio.wav", audio.read_bytes())
    output = FasterWhisperProvider(tmp_path).transcribe(audio, source, 0.25, "en")
    assert output.raw_text == " Raw words."
    assert output.corrected_text is None
    assert options["local_files_only"] is True
    assert options["vad_filter"] is True
    assert "initial_prompt" not in options
    with pytest.raises(AudioError, match="language"):
        FasterWhisperProvider(tmp_path).transcribe(audio, source, 0.25, "zh")


@pytest.mark.skipif(
    not os.environ.get("LECTURE_COPILOT_ASR_SMOKE_MODEL"), reason="Optional local model smoke test"
)
def test_actual_model_on_synthetic_english(tmp_path):
    path = tmp_path / "speech.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "flite=text='Depreciation means allocation of asset cost.'",
            "-ar",
            "16000",
            str(path),
        ],
        check=True,
    )
    output = IsolatedTranscriptionService(
        Path(os.environ["LECTURE_COPILOT_ASR_SMOKE_MODEL"])
    ).transcribe(path.name, path.read_bytes(), "en")
    assert output.segments and output.raw_text.strip()
    assert output.engine == "faster-whisper"
    assert output.corrected_text is None
    assert output.inference_seconds > 0


def test_decoder_timeout_and_worker_invalid_output(tmp_path, monkeypatch):
    original = subprocess.run

    def timeout(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr("lecture_copilot.asr.audio.subprocess.run", timeout)
    path = tmp_path / "audio.wav"
    path.write_bytes(wav_bytes())
    with pytest.raises(ASRTimeout):
        decode_audio(path, tmp_path / "decoded.wav", "wav")

    def invalid(command, **kwargs):
        if command[0].endswith("ffmpeg"):
            return original(command, **kwargs)
        (Path(command[-1]) / "result.json").write_text('{"raw_text":"invented"}')

    monkeypatch.setattr("lecture_copilot.asr.service.subprocess.run", invalid)
    with pytest.raises(ASRFailed):
        IsolatedTranscriptionService(tmp_path).transcribe("audio.wav", wav_bytes(), "en")


def test_models_reject_rewritten_raw_text_and_invalid_timestamps():
    from pydantic import ValidationError

    source, _ = inspect_audio("audio.wav", wav_bytes())
    data = result(source).model_dump()
    for changes in [
        {"raw_text": "rewritten"},
        {"corrected_text": "correction"},
        {"duration_seconds": float("nan")},
        {"segments": [{"start_seconds": 1, "end_seconds": 0, "text": " Original speech."}]},
        {"segments": [{"start_seconds": 0, "end_seconds": 2, "text": " Original speech."}]},
    ]:
        with pytest.raises(ValidationError):
            TranscriptionResult.model_validate({**data, **changes})


def test_api_course_binding_requires_current_snapshot(tmp_path):
    from test_courses import pack

    from lecture_copilot.api.courses import get_course_repository
    from lecture_copilot.courses.repository import SQLiteCourseRepository

    repository = SQLiteCourseRepository(tmp_path / "courses.sqlite3")

    class Service:
        def transcribe(self, filename, content, language):
            source, _ = inspect_audio(filename, content)
            return result(source)

    app.dependency_overrides[get_transcription_service] = lambda: Service()
    app.dependency_overrides[get_course_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            original = pack(client)
            client.post("/api/v1/courses", json=original)
            response = client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("audio.wav", wav_bytes())},
                data={"course_id": original["course_id"], "course_version": 1},
            )
            assert response.status_code == 200
            assert (
                response.json()["course"]["content_fingerprint"] == original["content_fingerprint"]
            )
            assert response.json()["course"]["course_version"] == 1
            assert (
                client.post(
                    "/api/v1/audio/transcribe",
                    files={"file": ("audio.wav", wav_bytes())},
                    data={"course_id": original["course_id"], "course_version": 2},
                ).status_code
                == 409
            )
    finally:
        app.dependency_overrides.pop(get_transcription_service)
        app.dependency_overrides.pop(get_course_repository)


@pytest.mark.parametrize(
    "initial,retry,succeeds,calls",
    [
        ([(0, 1.4, " original")], [(0, 0.25, " aligned")], True, 2),
        ([(0, 1.4, " original")], [(0, 1.4, " still invalid")], False, 2),
        ([(0, 1.4, " original")], [], False, 2),
        ([(0.2, 1.4, " first"), (0, 0.1, " unordered")], [], False, 1),
        ([(0, float("nan"), " invalid")], [], False, 1),
        ([(0, 1.25, " tolerated")], [], True, 1),
    ],
)
def test_timestamp_recovery_is_bounded_and_preserves_native_attempt(
    tmp_path, monkeypatch, initial, retry, succeeds, calls
):
    from pydantic import ValidationError

    for name in ("model.bin", "config.json", "tokenizer.json"):
        (tmp_path / name).write_bytes(b"")
    options = []

    class Model:
        supported_languages = ("en",)

        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, samples, **kwargs):
            options.append(kwargs)
            data = initial if len(options) == 1 else retry
            return iter(
                SimpleNamespace(start=a, end=b, text=t) for a, b, t in data
            ), SimpleNamespace(language="en")

    monkeypatch.setattr("lecture_copilot.asr.provider.version", lambda _: "test")
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as h:
        h.setnchannels(1)
        h.setsampwidth(2)
        h.setframerate(16000)
        h.writeframes(b"\0\0" * 4000)
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    provider = FasterWhisperProvider(tmp_path)
    if succeeds:
        result = provider.transcribe(audio, source, 0.25, "auto")
        if calls == 2:
            assert result.raw_text == " aligned"
            assert result.timestamp_recovery.original_raw_text == " original"
            assert result.timestamp_recovery.original_segments[0].end_seconds == 1.4
            assert result.segments[0].end_seconds == 0.25
            assert options[1]["word_timestamps"] is True
            assert options[1]["language"] == "en"
            assert TranscriptionResult.model_validate_json(result.model_dump_json()) == result
            payload = result.model_dump()
            payload["timestamp_recovery"]["original_raw_text"] = "tampered"
            with pytest.raises(ValidationError, match="original raw text"):
                TranscriptionResult.model_validate(payload)
            payload = result.model_dump()
            payload["timestamp_recovery"]["original_segments"][0]["end_seconds"] = 0.25
            with pytest.raises(ValidationError, match="requires an original duration overrun"):
                TranscriptionResult.model_validate(payload)
        else:
            assert result.timestamp_recovery is None
        assert result.corrected_text is None
    else:
        with pytest.raises(ValidationError):
            provider.transcribe(audio, source, 0.25, "auto")
    assert len(options) == calls


@pytest.mark.skipif(
    not os.environ.get("LECTURE_COPILOT_ASR_SMOKE_MODEL"), reason="Optional local model smoke test"
)
def test_actual_model_repeated_short_speech_recovery(tmp_path):
    from lecture_copilot.asr.warm_service import WarmTranscriptionService

    phrase = tmp_path / "phrase.wav"
    loop = tmp_path / "loop.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "flite=text='Depreciation means allocation of asset cost.'",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(phrase),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-stream_loop",
            "-1",
            "-i",
            str(phrase),
            "-t",
            "8",
            str(loop),
        ],
        check=True,
    )
    model = Path(os.environ["LECTURE_COPILOT_ASR_SMOKE_MODEL"])
    one_shot = IsolatedTranscriptionService(model).transcribe(loop.name, loop.read_bytes(), "en")
    assert one_shot.raw_text.strip() and one_shot.corrected_text is None
    assert all(s.end_seconds <= one_shot.duration_seconds + 1 for s in one_shot.segments)
    service = WarmTranscriptionService(model)
    try:
        warm = service.transcribe(loop.name, loop.read_bytes(), "en")
        assert warm.raw_text.strip() and warm.corrected_text is None
        assert all(s.end_seconds <= warm.duration_seconds + 1 for s in warm.segments)
    finally:
        service.close()

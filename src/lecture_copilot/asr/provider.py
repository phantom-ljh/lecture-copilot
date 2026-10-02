import hashlib
import time
import wave
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

from lecture_copilot.asr.audio import ASRUnavailable, AudioError
from lecture_copilot.asr.models import (
    AudioSource,
    TimestampRecovery,
    TranscriptionResult,
    TranscriptSegment,
)


class ASRProvider(Protocol):
    def transcribe(
        self, audio: Path, source: AudioSource, duration: float, language: str
    ) -> TranscriptionResult: ...


class FasterWhisperProvider:
    def __init__(self, model_path: Path):
        if not model_path.is_dir() or not all(
            (model_path / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")
        ):
            raise ASRUnavailable("configure a complete local CTranslate2 Whisper model directory")
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ASRUnavailable("install lecture-copilot[asr]") from exc
        self.model_name = model_path.name
        with (model_path / "model.bin").open("rb") as weights:
            self.model_sha256 = hashlib.file_digest(weights, "sha256").hexdigest()
        self.model = WhisperModel(
            str(model_path.resolve()),
            device="cpu",
            compute_type="int8",
            cpu_threads=2,
            num_workers=1,
            local_files_only=True,
        )

    def transcribe(
        self, audio: Path, source: AudioSource, duration: float, language: str
    ) -> TranscriptionResult:
        import numpy as np

        if language != "auto" and language not in self.model.supported_languages:
            raise AudioError("selected language is not supported by the configured model")

        with wave.open(str(audio), "rb") as handle:
            samples = (
                np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype("float32")
                / 32768
            )
        started = time.perf_counter()
        segments, info = self.model.transcribe(
            samples,
            language=None if language == "auto" else language,
            beam_size=5,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        result = [
            TranscriptSegment(start_seconds=item.start, end_seconds=item.end, text=item.text)
            for item in segments
        ]
        recovery = None
        if any(item.end_seconds > duration + 1 for item in result):
            # Preserve the rejected native decode before one bounded alignment retry.
            # Do not clamp timestamps or retry malformed/reordered segment output.
            recovery = TimestampRecovery(
                original_segments=result, original_raw_text="".join(item.text for item in result)
            )
            segments, info = self.model.transcribe(
                samples,
                language=info.language,
                beam_size=5,
                vad_filter=True,
                condition_on_previous_text=False,
                word_timestamps=True,
            )
            result = [
                TranscriptSegment(start_seconds=item.start, end_seconds=item.end, text=item.text)
                for item in segments
            ]
        return TranscriptionResult(
            source=source,
            engine="faster-whisper",
            engine_version=version("faster-whisper"),
            model_sha256=self.model_sha256,
            model_name=self.model_name,
            language=info.language,
            duration_seconds=duration,
            inference_seconds=time.perf_counter() - started,
            segments=result,
            raw_text="".join(item.text for item in result),
            timestamp_recovery=recovery,
        )

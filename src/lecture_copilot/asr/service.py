import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.asr.audio import (
    ASRFailed,
    ASRTimeout,
    ASRUnavailable,
    AudioError,
    decode_audio,
    inspect_audio,
)
from lecture_copilot.asr.hint_policy import UNSUPPORTED_HINT_MESSAGE, ASRHintsUnsupported
from lecture_copilot.asr.models import ASRDecodingHints, TranscriptionResult


class IsolatedTranscriptionService:
    def __init__(self, model_path: Path | None, timeout_seconds: int = 180):
        self.model_path, self.timeout_seconds = model_path, timeout_seconds

    def transcribe(self, filename: str, content: bytes, language: str,
                   *, decoding_hints: ASRDecodingHints | None = None,
                   preview_start_sample: int | None = None) -> TranscriptionResult:
        if preview_start_sample is not None and (type(preview_start_sample) is not int
                or not 0 < preview_start_sample <= 115200000 - 144000
                or filename != "preview.wav" or language != "en"):
            raise AudioError("invalid rolling preview context")
        if decoding_hints is not None:
            decoding_hints = ASRDecodingHints.model_validate_json(decoding_hints.model_dump_json())
            if language != "en":
                raise AudioError("course decoding hints require explicit English")
        source, format_name = inspect_audio(filename, content)
        if self.model_path is None:
            raise ASRUnavailable("configure a local model before transcription")
        with TemporaryDirectory(prefix="lecture-audio-") as temporary:
            directory = Path(temporary)
            (directory / "input").write_bytes(content)
            duration = decode_audio(directory / "input", directory / "normalized.wav", format_name)
            if preview_start_sample is not None and duration != 9:
                raise AudioError("rolling preview context requires nine seconds")
            (directory / "manifest.json").write_text(
                json.dumps(
                    {
                        **({"preview_start_sample": preview_start_sample}
                           if preview_start_sample is not None else {}),
                        "source": source.model_dump(),
                        "duration": duration,
                        "language": language,
                        "model_path": str(self.model_path.resolve()),
                        "decoding_hints": (decoding_hints.model_dump(mode="json")
                                           if decoding_hints else None),
                    }
                )
            )
            try:
                self._run_worker(directory)
                return self._read_result(directory, source, duration, decoding_hints)
            except (ASRFailed, ASRTimeout, ASRUnavailable):
                self._discard_worker()
                raise

    def _run_worker(self, directory: Path):
        try:
            subprocess.run(
                [sys.executable, "-m", "lecture_copilot.asr.worker", str(directory)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=self.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise ASRTimeout("ASR timed out") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ASRFailed("ASR worker failed") from exc

    def _discard_worker(self):
        pass  # One-shot subprocess.run already reaps its worker.

    def close(self):
        pass

    @staticmethod
    def _read_result(directory, source, duration, decoding_hints=None):
        try:
            path = directory / "result.json"
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("output exceeds limit")
            data = json.loads(path.read_bytes())
            if data.get("error") == "unsupported_hints":
                raise ASRHintsUnsupported(UNSUPPORTED_HINT_MESSAGE)
            if data.get("error") == "unsupported_language":
                raise AudioError("selected language or course hints are unsupported by the configured model")
            if data.get("error") == "unavailable":
                raise ASRUnavailable("ASR model or package is unavailable")
            if data.get("error"):
                raise ASRFailed("ASR could not process audio")
            result = TranscriptionResult.model_validate(data)
            if (
                result.source != source
                or result.duration_seconds != duration
                or result.course is not None
                or result.decoding_hints != decoding_hints
            ):
                raise ValueError("unexpected worker source")
            return result
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise ASRFailed("invalid ASR worker output") from exc

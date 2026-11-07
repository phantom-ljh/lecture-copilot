import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.translation.models import (
    MAX_RESULT_BYTES,
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.provider import MODEL_FILES


def translation_available(model_path: Path | None) -> bool:
    return bool(
        model_path
        and all((model_path / name).is_file() for name in MODEL_FILES)
        and importlib.util.find_spec("ctranslate2")
        and importlib.util.find_spec("sentencepiece")
    )


class IsolatedTranslationService:
    result_type = TranslationResult

    def is_available(self):
        return translation_available(self.model_path)

    def __init__(self, model_path: Path | None, timeout_seconds: int = 60):
        self.model_path = model_path
        self.timeout_seconds = timeout_seconds

    def _run_worker(self, directory: Path):
        subprocess.run(
            [sys.executable, "-m", "lecture_copilot.translation.worker", str(directory)],
            check=True,
            timeout=self.timeout_seconds,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def translate(self, text: str) -> TranslationResult:
        TranslationRequest(text=text)
        if not self.is_available():
            raise TranslationUnavailable()
        with TemporaryDirectory(prefix="lecture-translation-") as temporary:
            directory = Path(temporary)
            (directory / "manifest.json").write_text(
                json.dumps({"text": text, "model_path": str(self.model_path.resolve())}),
                encoding="utf-8",
            )
            try:
                self._run_worker(directory)
                result_file = directory / "result.json"
                if result_file.stat().st_size > MAX_RESULT_BYTES:
                    raise TranslationFailed()
                data = json.loads(result_file.read_text(encoding="utf-8"))
                if data.get("error") == "unavailable":
                    raise TranslationUnavailable()
                result = self.result_type.model_validate(data)
                if result.source_text != text:
                    raise TranslationFailed()
                return result
            except KeyboardInterrupt:
                self._discard_worker()
                raise
            except subprocess.TimeoutExpired as exc:
                self._discard_worker()
                raise TranslationTimeout() from exc
            except (TranslationUnavailable, TranslationFailed, TranslationTimeout):
                self._discard_worker()
                raise
            except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
                self._discard_worker()
                raise TranslationFailed() from exc

    def _discard_worker(self):
        pass  # One-shot subprocess.run already reaps its worker.

    def close(self):
        pass

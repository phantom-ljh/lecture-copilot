"""Opt-in remote translation service backed by a DeepSeek-compatible endpoint."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.config import settings
from lecture_copilot.translation.models import (
    MAX_RESULT_BYTES,
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)


def deepseek_translation_available() -> bool:
    return bool(
        settings.translation_engine == "deepseek"
        and settings.deepseek_api_key
        and settings.deepseek_base_url
        and settings.deepseek_model
    )


class DeepSeekTranslationService:
    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        model: str,
        timeout_seconds: int = 60,
    ):
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.timeout_seconds = timeout_seconds

    def _run_worker(self, directory: Path):
        env = dict(os.environ)
        env["LECTURE_COPILOT_DEEPSEEK_API_KEY"] = self.api_key or ""
        subprocess.run(
            [
                sys.executable,
                "-m",
                "lecture_copilot.translation.deepseek_worker",
                str(directory),
            ],
            check=True,
            timeout=self.timeout_seconds,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )

    def translate(self, text: str) -> TranslationResult:
        TranslationRequest(text=text)
        if not self.api_key:
            raise TranslationUnavailable()
        with TemporaryDirectory(prefix="lecture-deepseek-") as temporary:
            directory = Path(temporary)
            (directory / "manifest.json").write_text(
                json.dumps(
                    {
                        "text": text,
                        "base_url": self.base_url,
                        "model": self.model,
                        "timeout_seconds": self.timeout_seconds,
                    }
                ),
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
                if data.get("error") == "timeout":
                    raise TranslationTimeout()
                result = TranslationResult.model_validate(data)
                if result.source_text != text:
                    raise TranslationFailed()
                return result
            except subprocess.TimeoutExpired as exc:
                raise TranslationTimeout() from exc
            except TranslationUnavailable:
                raise
            except TranslationTimeout:
                raise
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                raise TranslationFailed() from exc

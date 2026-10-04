"""Isolated worker for the optional DeepSeek translation provider."""

import json
import os
import sys
from pathlib import Path

from lecture_copilot.translation.deepseek import DeepSeekTranslationProvider
from lecture_copilot.translation.models import (
    MAX_RESULT_BYTES,
    TranslationTimeout,
    TranslationUnavailable,
)


def main():
    directory = Path(sys.argv[1])
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        api_key = os.environ.get("LECTURE_COPILOT_DEEPSEEK_API_KEY")
        if not api_key:
            raise TranslationUnavailable()
        provider = DeepSeekTranslationProvider(
            api_key,
            base_url=manifest["base_url"],
            model=manifest["model"],
            timeout_seconds=manifest["timeout_seconds"],
        )
        serialized = provider.translate(manifest["text"]).model_dump_json()
        if len(serialized.encode("utf-8")) > MAX_RESULT_BYTES:
            raise ValueError("output exceeds budget")
    except TranslationUnavailable:
        serialized = json.dumps({"error": "unavailable"})
    except TranslationTimeout:
        serialized = json.dumps({"error": "timeout"})
    except Exception:  # noqa: BLE001 - isolate remote/provider failures and keep private input out of stderr.
        serialized = json.dumps({"error": "failed"})
    (directory / "result.json").write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main()

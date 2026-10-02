import json
import os
import sys
from pathlib import Path

from lecture_copilot.translation.models import MAX_RESULT_BYTES, TranslationUnavailable
from lecture_copilot.translation.provider import MarianTranslationProvider


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    directory = Path(sys.argv[1])
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        provider = MarianTranslationProvider(Path(manifest["model_path"]))
        serialized = provider.translate(manifest["text"]).model_dump_json()
        if len(serialized.encode("utf-8")) > MAX_RESULT_BYTES:
            raise ValueError("output exceeds budget")
    except TranslationUnavailable:
        serialized = json.dumps({"error": "unavailable"})
    except Exception:  # noqa: BLE001 - isolate native and provider failures.
        serialized = json.dumps({"error": "failed"})
    (directory / "result.json").write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main()

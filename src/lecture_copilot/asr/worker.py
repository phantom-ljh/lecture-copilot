import json
import os
import sys
from pathlib import Path

from lecture_copilot.asr.audio import ASRUnavailable, AudioError
from lecture_copilot.asr.hint_policy import ASRHintsUnsupported
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_worker import process_job


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    directory = Path(sys.argv[1])
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        provider = FasterWhisperProvider(Path(manifest["model_path"]))
        serialized = process_job(directory, provider)
    except ASRHintsUnsupported:
        serialized = json.dumps({"error": "unsupported_hints"})
    except AudioError:
        serialized = json.dumps({"error": "unsupported_language"})
    except ASRUnavailable:
        serialized = json.dumps({"error": "unavailable"})
    except Exception:  # noqa: BLE001 - native/provider failures are isolated at this process boundary.
        serialized = json.dumps({"error": "failed"})
    (directory / "result.json").write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main()

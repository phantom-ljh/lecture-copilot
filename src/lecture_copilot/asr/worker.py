import json
import os
import sys
from pathlib import Path

from lecture_copilot.asr.audio import ASRUnavailable, AudioError
from lecture_copilot.asr.models import AudioSource
from lecture_copilot.asr.provider import FasterWhisperProvider


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    directory = Path(sys.argv[1])
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        provider = FasterWhisperProvider(Path(manifest["model_path"]))
        result = provider.transcribe(
            directory / "normalized.wav",
            AudioSource.model_validate(manifest["source"]),
            manifest["duration"],
            manifest["language"],
        )
        serialized = result.model_dump_json()
        if len(serialized.encode()) > 2 * 1024 * 1024:
            raise ValueError("ASR output exceeds budget")
    except AudioError:
        serialized = json.dumps({"error": "unsupported_language"})
    except ASRUnavailable:
        serialized = json.dumps({"error": "unavailable"})
    except Exception:  # noqa: BLE001 - native/provider failures are isolated at this process boundary.
        serialized = json.dumps({"error": "failed"})
    (directory / "result.json").write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main()

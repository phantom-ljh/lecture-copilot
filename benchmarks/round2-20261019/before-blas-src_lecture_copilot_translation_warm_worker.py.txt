"""Private pipe worker retaining a local translator across bounded text jobs."""

import json
import os
from multiprocessing.connection import Connection
from pathlib import Path

from lecture_copilot.translation.models import MAX_RESULT_BYTES, TranslationUnavailable
from lecture_copilot.translation.provider import MarianTranslationProvider


def process_job(directory: Path, provider):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    serialized = provider.translate(manifest["text"]).model_dump_json()
    if len(serialized.encode("utf-8")) > MAX_RESULT_BYTES:
        raise ValueError("translation output exceeds budget")
    return serialized


def serve_worker(connection: Connection, model_path: Path, provider_factory=MarianTranslationProvider):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    provider = None
    try:
        while True:
            request = json.loads(connection.recv_bytes(2048))
            directory = Path(request["directory"])
            retire = False
            try:
                if provider is None:
                    provider = provider_factory(model_path)
                serialized = process_job(directory, provider)
            except TranslationUnavailable:
                serialized = json.dumps({"error": "unavailable"})
                retire = True
            except Exception:  # noqa: BLE001 - suppress private provider/native diagnostics.
                serialized = json.dumps({"error": "failed"})
                retire = True
            (directory / "result.json").write_text(serialized, encoding="utf-8")
            connection.send_bytes(request["request_id"].encode("ascii"))
            del request, directory, serialized
            if retire:
                return
    except (EOFError, OSError, ValueError, KeyError, TypeError):
        return
    finally:
        connection.close()

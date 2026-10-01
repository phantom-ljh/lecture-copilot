"""Private one-file conversion worker, invoked by the bounded parsing service."""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

from lecture_copilot.ingestion.docling_adapter import DoclingDocumentParser
from lecture_copilot.ingestion.models import SourceDocument
from lecture_copilot.ingestion.parser import DocumentParsingError


def main() -> None:
    directory = Path(sys.argv[1])
    manifest = json.loads((directory / "manifest.json").read_text())
    source = SourceDocument.model_validate(manifest["source"])
    try:
        # Converter libraries can print source fragments: never expose those logs.
        with (
            open(os.devnull, "w") as sink,
            contextlib.redirect_stdout(sink),
            contextlib.redirect_stderr(sink),
            (directory / "input").open("rb") as stream,
        ):
            parsed = DoclingDocumentParser(
                max_pages=manifest["max_pages"],
                max_bytes=source.size_bytes,
            ).parse(source, stream)
        payload = json.dumps({"document": parsed.model_dump(mode="json")}).encode()
        if len(payload) > manifest["max_output_bytes"]:
            payload = b'{"error":"result_too_large"}'
    except DocumentParsingError as exc:
        payload = json.dumps({"error": exc.code}).encode()
    except Exception:  # noqa: BLE001 - private worker boundary must not expose document content
        payload = b'{"error":"parser_failed"}'
    (directory / "result.json").write_bytes(payload)


if __name__ == "__main__":
    main()

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument
from lecture_copilot.ingestion.parser import (
    DocumentParsingError,
    ParserDependencyError,
    ParserOutputLimitError,
    ParserTimeoutError,
)


class IsolatedParsingService:
    """One subprocess per document; a timeout terminates the actual converter."""

    def __init__(self, max_pages: int = 200, timeout_seconds: int = 60) -> None:
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = 8 * 1024 * 1024

    def parse(self, source: SourceDocument, content: bytes) -> ParsedDocument:
        with TemporaryDirectory(prefix="lecture-copilot-") as temporary:
            directory = Path(temporary)
            (directory / "input").write_bytes(content)
            (directory / "manifest.json").write_text(
                json.dumps(
                    {
                        "source": source.model_dump(mode="json"),
                        "max_pages": self.max_pages,
                        "max_output_bytes": self.max_output_bytes,
                    }
                )
            )
            try:
                subprocess.run(
                    [sys.executable, "-m", "lecture_copilot.ingestion.worker", temporary],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=self.timeout_seconds,
                    check=True,
                )
            except subprocess.TimeoutExpired as exc:
                raise ParserTimeoutError("Document parsing exceeded the time limit") from exc
            except (subprocess.CalledProcessError, OSError) as exc:
                raise DocumentParsingError("Document parsing worker failed") from exc
            try:
                result_path = directory / "result.json"
                if result_path.stat().st_size > self.max_output_bytes:
                    raise ParserOutputLimitError("Parsed result exceeds the output limit")
                result = json.loads(result_path.read_bytes())
                if not isinstance(result, dict):
                    raise TypeError("Worker result must be a JSON object")
                error = result.get("error")
                if error == "dependency_unavailable":
                    raise ParserDependencyError("Install lecture-copilot[ingestion] to parse files")
                if error == "result_too_large":
                    raise ParserOutputLimitError("Parsed result exceeds the output limit")
                if error:
                    raise DocumentParsingError("Document could not be fully parsed")
                parsed = ParsedDocument.model_validate(result["document"])
                if parsed.source != source:
                    raise DocumentParsingError("Parser returned an unexpected source document")
                return parsed
            except DocumentParsingError:
                raise
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise DocumentParsingError(
                    "Document parsing worker returned an invalid result"
                ) from exc

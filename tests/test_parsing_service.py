import json
import subprocess
from pathlib import Path

import pytest

from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument, SourceFormat
from lecture_copilot.ingestion.parser import (
    DocumentParsingError,
    ParserDependencyError,
    ParserOutputLimitError,
    ParserTimeoutError,
)
from lecture_copilot.ingestion.service import IsolatedParsingService


def source() -> SourceDocument:
    return SourceDocument(
        filename="course.pdf",
        source_format=SourceFormat.PDF,
        media_type="application/pdf",
        size_bytes=4,
        sha256="a" * 64,
    )


@pytest.mark.parametrize(
    "outcome,exception",
    [
        ("success", None),
        ("timeout", ParserTimeoutError),
        ("dependency_unavailable", ParserDependencyError),
        ("parser_failed", DocumentParsingError),
        ("result_too_large", ParserOutputLimitError),
        ("invalid_json", DocumentParsingError),
        ("non_object_json", DocumentParsingError),
        ("wrong_source", DocumentParsingError),
        ("oversized_result", ParserOutputLimitError),
    ],
)
def test_worker_protocol_and_cleanup(monkeypatch, outcome, exception) -> None:
    created = []
    original = source()

    def run(args, **options):
        directory = Path(args[-1])
        created.append(directory)
        assert (directory / "input").read_bytes() == b"data"
        assert options["timeout"] == 3
        assert options["stdout"] == subprocess.DEVNULL
        assert options["stderr"] == subprocess.DEVNULL
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(args, 3)
        if outcome == "invalid_json":
            payload = "not json"
        elif outcome == "non_object_json":
            payload = "[]"
        elif outcome == "oversized_result":
            payload = "a" * 10001
        elif outcome in {"success", "wrong_source"}:
            returned = original if outcome == "success" else source()
            payload = json.dumps(
                {
                    "document": ParsedDocument(source=returned, parser_name="test").model_dump(
                        mode="json"
                    )
                }
            )
        else:
            payload = json.dumps({"error": outcome})
        (directory / "result.json").write_text(payload)

    monkeypatch.setattr(subprocess, "run", run)
    service = IsolatedParsingService(timeout_seconds=3)
    service.max_output_bytes = 10000
    if exception:
        with pytest.raises(exception):
            service.parse(original, b"data")
    else:
        assert service.parse(original, b"data").source == original
    assert len(created) == 1
    assert not created[0].exists()

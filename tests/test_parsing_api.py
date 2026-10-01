from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.api.ingestion import get_parsing_service
from lecture_copilot.config import settings
from lecture_copilot.ingestion.models import ParsedDocument
from lecture_copilot.ingestion.parser import ParserDependencyError, ParserTimeoutError
from lecture_copilot.main import app


@pytest.fixture
def client():
    calls = []

    class Service:
        def parse(self, source, content):
            calls.append(source.filename)
            if source.filename == "slow.pdf":
                raise ParserTimeoutError("Parsing time limit reached")
            if source.filename == "missing.pdf":
                raise ParserDependencyError("Parser unavailable")
            assert content.startswith(b"%PDF")
            return ParsedDocument(source=source, parser_name="test")

    app.dependency_overrides[get_parsing_service] = Service
    try:
        with TestClient(app) as connection:
            yield connection, calls
    finally:
        app.dependency_overrides.pop(get_parsing_service, None)


def test_batch_independent_success_and_failures(client) -> None:
    connection, calls = client
    response = connection.post(
        "/api/v1/ingestion/parse",
        files=[
            ("files", (name, b"%PDF-1.7 content"))
            for name in ["slow.pdf", "notes.txt", "missing.pdf", "good.pdf"]
        ],
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["source"]["filename"] for item in body["parsed"]] == ["good.pdf"]
    assert [item["code"] for item in body["rejected"]] == [
        "parse_timeout",
        "invalid_file",
        "dependency_unavailable",
    ]
    assert calls == ["slow.pdf", "missing.pdf", "good.pdf"]


def test_batch_limit_does_not_start_workers(client) -> None:
    connection, calls = client
    response = connection.post(
        "/api/v1/ingestion/parse",
        files=[("files", (f"{i}.pdf", b"%PDF-1.7")) for i in range(settings.parse_max_files + 1)],
    )
    assert response.status_code == 413
    assert not calls


def test_file_limit_and_false_office_container_do_not_start_workers(client, monkeypatch) -> None:
    connection, calls = client
    monkeypatch.setattr(settings, "parse_max_upload_mb", 1)
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("unrelated.txt", "Not a presentation")
    response = connection.post(
        "/api/v1/ingestion/parse",
        files=[
            ("files", ("too_big.pdf", b"%PDF-" + b"a" * 1024 * 1024)),
            ("files", ("fake.pptx", buffer.getvalue())),
        ],
    )
    assert [item["code"] for item in response.json()["rejected"]] == ["invalid_file"] * 2
    assert not calls

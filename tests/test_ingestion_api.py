from fastapi.testclient import TestClient

from lecture_copilot.main import app

client = TestClient(app)


def test_inspection_accepts_supported_file_and_reports_rejections() -> None:
    response = client.post(
        "/api/v1/ingestion/inspect",
        files=[
            ("files", ("lecture.pdf", b"%PDF-1.7\nmock content", "application/pdf")),
            ("files", ("notes.txt", b"hello", "text/plain")),
            (
                "files",
                (
                    "fake.docx",
                    b"not an office container",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
        ],
    )

    assert response.status_code == 200
    body = response.json()

    assert len(body["accepted"]) == 1
    assert body["accepted"][0]["filename"] == "lecture.pdf"
    assert body["accepted"][0]["source_format"] == "pdf"
    assert len(body["rejected"]) == 2
    assert "unsupported file type" in body["rejected"][0]["reason"]
    assert "Office ZIP container" in body["rejected"][1]["reason"]

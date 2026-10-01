from fastapi.testclient import TestClient

from lecture_copilot.main import app


def parsed_document() -> dict:
    return {
        "source": {
            "id": "00000000-0000-0000-0000-000000000001",
            "filename": "course.pdf",
            "source_format": "pdf",
            "media_type": "application/pdf",
            "size_bytes": 1,
            "sha256": "a" * 64,
        },
        "parser_name": "test",
        "elements": [
            {
                "source_document_id": "00000000-0000-0000-0000-000000000001",
                "element_index": 0,
                "kind": "paragraph",
                "text": "Depreciation: allocation of asset cost.",
            }
        ],
    }


def test_build_endpoint_and_duplicate_documents() -> None:
    doc = parsed_document()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/context/build",
            json={
                "course": {"name": "Accounting"},
                "documents": [doc],
            },
        )
        assert response.status_code == 200
        assert response.json()["glossary"][0]["term"] == "Depreciation"
        response = client.post(
            "/api/v1/context/build",
            json={
                "course": {"name": "Accounting"},
                "documents": [doc, doc],
            },
        )
        assert response.status_code == 422


def test_build_rejects_missing_documents_and_wrong_source() -> None:
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/context/build",
                json={
                    "course": {"name": "Accounting"},
                    "documents": [],
                },
            ).status_code
            == 422
        )
        doc = parsed_document()
        doc["elements"][0]["source_document_id"] = "00000000-0000-0000-0000-000000000002"
        assert (
            client.post(
                "/api/v1/context/build",
                json={
                    "course": {"name": "Accounting"},
                    "documents": [doc],
                },
            ).status_code
            == 422
        )

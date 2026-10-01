from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.courses.models import ReviewRequest
from lecture_copilot.courses.repository import CourseConflict, SQLiteCourseRepository
from lecture_copilot.main import app


def pack(client):
    source_id = str(uuid4())
    return client.post(
        "/api/v1/context/build",
        json={
            "course": {"name": "Accounting"},
            "documents": [
                {
                    "source": {
                        "id": source_id,
                        "filename": "lecture.pdf",
                        "source_format": "pdf",
                        "media_type": "application/pdf",
                        "size_bytes": 1,
                        "sha256": "a" * 64,
                    },
                    "parser_name": "test",
                    "elements": [
                        {
                            "source_document_id": source_id,
                            "element_index": 0,
                            "kind": "paragraph",
                            "locator": {"page_number": 2},
                            "text": "Depreciation: allocation of asset cost.\nCost Volume Profit (CVP)",
                        }
                    ],
                }
            ],
        },
    ).json()


@pytest.fixture
def saved_client(tmp_path):
    repository = SQLiteCourseRepository(tmp_path / "private" / "courses.sqlite3")
    app.dependency_overrides[get_course_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            yield client, repository
    finally:
        app.dependency_overrides.pop(get_course_repository)


def review(version=1, **kwargs):
    return dict(
        expected_version=version,
        category="glossary",
        item_index=0,
        label="Depreciation",
        value="Reviewed definition",
        **kwargs,
    )


def test_save_reload_review_history_and_retry_preserve_original(saved_client):
    client, repository = saved_client
    original = pack(client)
    response = client.post("/api/v1/courses", json=original)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    saved = response.json()
    assert saved["version"] == 1
    course_id = original["course_id"]
    url = f"/api/v1/courses/{course_id}"
    for version, value in [(1, "Reviewed definition"), (2, "Revised definition")]:
        body = review(version)
        body["value"] = value
        response = client.patch(url + "/reviews", json=body)
        assert response.status_code == 200
        assert response.json()["original_pack"] == original
    # New repository instance simulates process restart, not in-memory state.
    reloaded = SQLiteCourseRepository(repository.path).load(course_id)
    assert reloaded.version == 3
    assert [event.value for event in reloaded.history] == [
        "Reviewed definition",
        "Revised definition",
    ]
    assert client.get(url).json() == reloaded.model_dump(mode="json")
    assert client.post("/api/v1/courses", json=original).json()["version"] == 3
    altered = dict(original, course_name="different")
    assert client.post("/api/v1/courses", json=altered).status_code == 409
    assert client.get("/api/v1/courses").json()[0]["version"] == 3
    assert client.get("/api/v1/courses?offset=1").json() == []
    assert Path(repository.path).stat().st_mode & 0o777 == 0o600


def test_conflicts_missing_items_and_evidence_mutation_are_rejected(saved_client):
    client, _ = saved_client
    original = pack(client)
    client.post("/api/v1/courses", json=original)
    url = f"/api/v1/courses/{original['course_id']}/reviews"
    assert client.patch(url, json=review(evidence=[])).status_code == 422
    for key, value in [
        ("category", "topics"),
        ("item_index", 500),
        ("label", "   "),
        ("value", ""),
        ("expected_version", 0),
    ]:
        body = review()
        body[key] = value
        assert client.patch(url, json=body).status_code == 422
    assert client.patch(url, json=review()).status_code == 200
    assert client.patch(url, json=review()).status_code == 409
    assert client.get(f"/api/v1/courses/{uuid4()}").status_code == 404
    assert client.patch(f"/api/v1/courses/{uuid4()}/reviews", json=review()).status_code == 404
    body = review(2)
    body.update(category="acronyms", label="CVP", value="Cost Volume Profit")
    assert client.patch(url, json=body).status_code == 200


def test_simultaneous_reviews_allow_only_one_writer(saved_client):
    client, repository = saved_client
    original = pack(client)
    client.post("/api/v1/courses", json=original)
    request = ReviewRequest(**review())

    def attempt():
        try:
            repository.review(original["course_id"], request)
            return "saved"
        except CourseConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: attempt(), range(2))) == ["conflict", "saved"]
    assert repository.load(original["course_id"]).version == 2


def test_oversized_review_rolls_back_without_losing_history(saved_client, monkeypatch):
    client, repository = saved_client
    original = pack(client)
    assert client.post("/api/v1/courses", json=original).status_code == 200
    before = repository.load(original["course_id"])
    monkeypatch.setattr("lecture_copilot.courses.repository.MAX_RECORD_BYTES", 1)
    response = client.patch(f"/api/v1/courses/{original['course_id']}/reviews", json=review())
    assert response.status_code == 422
    assert repository.load(original["course_id"]) == before

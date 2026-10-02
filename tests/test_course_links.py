import pytest
from fastapi.testclient import TestClient
from test_notes import transcript
from test_retrieval import confirm, course

from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.asr.models import CourseBinding
from lecture_copilot.courses.repository import SQLiteCourseRepository
from lecture_copilot.ingestion.models import ElementKind
from lecture_copilot.main import app
from lecture_copilot.notes.course_links import label_matches, link_course
from lecture_copilot.notes.models import NotesRequest
from lecture_copilot.notes.service import ExtractiveNotesService


def record_and_request():
    record = course(
        (ElementKind.HEADING, "Asset cost"),
        (
            ElementKind.PARAGRAPH,
            "Depreciation: allocation of asset cost.\nTax: statutory allowance.",
        ),
    )
    confirm(record, "glossary", 0, "Depreciation", "reviewed allocation")
    source = transcript()
    p = record.original_pack
    source.course = CourseBinding(
        course_id=p.course_id,
        course_name=p.course_name,
        course_version=record.version,
        content_fingerprint=p.content_fingerprint,
    )
    return record, NotesRequest(transcript=source, link_course=True)


@pytest.mark.parametrize(
    "label,speech,expected",
    [
        ("tax", "taxation", False),
        ("CVP", "SCVP", False),
        ("CVP", "(CVP)", True),
        ("Asset cost", "ASSET  COST is $2,000", True),
        ("Depreciation", "not depreciation", True),
        ("折旧", "累计折旧不是现金支出", True),
        ("Café", "Cafétax", False),
        ("a", "a word", False),
        ("x" * 121, "x" * 121, False),
        ("E = mc²", "E = mc²", True),
    ],
)
def test_exact_labels_are_matches_not_corrections(label, speech, expected):
    assert label_matches(label, speech) is expected


def test_reviewed_entry_original_evidence_and_only_used_sources_are_preserved():
    record, request = record_and_request()
    result = link_course(ExtractiveNotesService().extract(request), record)
    first = result.segments[0].matches
    assert first[0].label == "Depreciation" and first[0].value == "reviewed allocation"
    assert first[0].original_value == "allocation of asset cost."
    assert first[0].evidence == record.original_pack.glossary[0].evidence
    assert first[0].evidence[0].locator.page_number == 2
    assert first[0].evidence[0].additional_locators[0].page_number == 3
    assert result.sources[0].source.filename == "course.docx"
    assert all(e.label != "Tax" for g in result.segments for e in g.matches)
    assert request.transcript.corrected_text is None
    assert result.course == request.transcript.course


def test_confirmed_rename_does_not_match_stale_original_label():
    record, request = record_and_request()
    confirm(record, "glossary", 0, "Amortization", "reviewed value")
    result = link_course(ExtractiveNotesService().extract(request), record)
    assert not any(e.category == "glossary" for g in result.segments for e in g.matches)


def test_limit_and_omitted_matches_are_explicit():
    record = course(*[(ElementKind.HEADING, f"Cost {i}") for i in range(6)])
    request = NotesRequest(transcript=transcript([" Cost 0 Cost 1 Cost 2 Cost 3 Cost 4 Cost 5"]))
    links = link_course(ExtractiveNotesService().extract(request), record)
    assert len(links.segments[0].matches) == 3 and links.segments[0].omitted_matches == 3


def test_api_exact_course_binding_stale_missing_and_plain_fallback(tmp_path):
    record, request = record_and_request()
    repo = SQLiteCourseRepository(tmp_path / "courses.db")
    saved = repo.save(record.original_pack)
    from lecture_copilot.courses.models import ReviewRequest

    saved = repo.review(
        saved.original_pack.course_id,
        ReviewRequest(
            expected_version=1,
            category="glossary",
            item_index=0,
            label="Depreciation",
            value="reviewed allocation",
        ),
    )
    app.dependency_overrides[get_course_repository] = lambda: repo
    try:
        client = TestClient(app)
        payload = request.model_dump(mode="json")
        response = client.post("/api/v1/notes/extract", json=payload)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["course_links"]["course"]["course_version"] == 2
        payload["transcript"]["course"]["content_fingerprint"] = "b" * 64
        assert client.post("/api/v1/notes/extract", json=payload).status_code == 409
        payload = request.model_dump(mode="json")
        repo.review(
            saved.original_pack.course_id,
            ReviewRequest(
                expected_version=2,
                category="glossary",
                item_index=0,
                label="Depreciation",
                value="new review",
            ),
        )
        assert client.post("/api/v1/notes/extract", json=payload).status_code == 409
        payload["link_course"] = False
        plain = client.post("/api/v1/notes/extract", json=payload)
        assert plain.status_code == 200 and plain.json()["course_links"] is None
        payload["link_course"] = True
        from uuid import uuid4

        payload["transcript"]["course"]["course_id"] = str(uuid4())
        assert client.post("/api/v1/notes/extract", json=payload).status_code == 404
        payload["transcript"]["course"] = None
        assert client.post("/api/v1/notes/extract", json=payload).status_code == 422
    finally:
        app.dependency_overrides.pop(get_course_repository)


def test_course_budget_rejects_overlarge_entry_set():
    record, request = record_and_request()
    record.original_pack.topics = record.original_pack.topics * 2001
    with pytest.raises(ValueError, match="budget"):
        link_course(ExtractiveNotesService().extract(request), record)


def test_large_evidence_rejected_before_accumulating_excerpt_groups():
    record, request = record_and_request()
    evidence = record.original_pack.glossary[0].evidence[0]
    evidence.quote = 'x' * (2 * 1024 * 1024)
    evidence.end_char = evidence.start_char + len(evidence.quote)
    with pytest.raises(ValueError, match='evidence budget'):
        link_course(ExtractiveNotesService().extract(request), record)

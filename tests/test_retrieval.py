from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_context_builder import document

from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.context.builder import RuleBasedContextBuilder
from lecture_copilot.courses.models import ReviewEvent, SavedCourse
from lecture_copilot.courses.repository import SQLiteCourseRepository
from lecture_copilot.ingestion.models import ElementKind
from lecture_copilot.main import app
from lecture_copilot.models import Course
from lecture_copilot.retrieval.models import SearchRequest
from lecture_copilot.retrieval.service import LexicalCourseRetriever


def course(*items):
    pack = RuleBasedContextBuilder().build(Course(name="Accounting"), [document(*items)])
    now = datetime.now(UTC)
    return SavedCourse(original_pack=pack, version=1, created_at=now, updated_at=now)


def confirm(record, category, index, label, value):
    record.version += 1
    record.history.append(
        ReviewEvent(
            category=category,
            item_index=index,
            label=label,
            value=value,
            version=record.version,
            confirmed_at=datetime.now(UTC),
        )
    )


def search(record, query, **kwargs):
    return LexicalCourseRetriever().search(
        record,
        SearchRequest(
            query=query,
            expected_version=record.version,
            **kwargs,
        ),
    )


def test_reviewed_values_replace_stale_text_but_preserve_quotes():
    record = course((ElementKind.PARAGRAPH, "Depreciation: allocation of asset cost."))
    original = record.original_pack.model_dump_json()
    assert search(record, "depreciation").hits == []
    assert search(record, "depreciation", include_candidates=True).hits[0].status == "candidate"
    confirm(record, "glossary", 0, "Obsolete review", "previous value")
    confirm(record, "glossary", 0, "Amortization", "reviewed allocation")
    for query in ["Depreciation", "Obsolete", "previous", "asset"]:
        assert search(record, query, include_candidates=True).hits == []
    hit = search(record, "AMORTIZATION").hits[0]
    assert hit.status == "confirmed"
    assert hit.value == "reviewed allocation"
    assert hit.original_label == "Depreciation"
    assert hit.evidence == record.original_pack.glossary[0].evidence
    assert hit.evidence[0].locator.page_number == 2
    assert hit.evidence[0].additional_locators[0].page_number == 3
    assert record.original_pack.model_dump_json() == original
    assert search(record, "entirely unrelated").total_matches == 0


def test_ranking_token_boundaries_unicode_chinese_and_limit():
    record = course(
        (ElementKind.HEADING, "Cost"),
        (
            ElementKind.PARAGRAPH,
            "Cost: confirmed definition.\nArtifact: other content.\n累计折旧：累计资产成本分摊。",
        ),
        (ElementKind.FORMULA, "Revenue = Price * Volume"),
    )
    confirm(record, "glossary", 0, "Cost", "confirmed definition")
    hits = search(record, "ＣＯＳＴ", include_candidates=True, limit=1)
    assert hits.total_matches == 2
    assert len(hits.hits) == 1
    assert hits.hits[0].status == "confirmed"
    assert hits.hits[0].matched_tokens == ["cost"]
    assert search(record, "art", include_candidates=True).hits == []
    assert search(record, "折旧", include_candidates=True).hits[0].label == "累计折旧"
    assert search(record, "Price").hits[0].category == "formulas"
    assert search(record, "cost price").total_matches == 3  # Explicit partial-token matching.
    with pytest.raises(ValueError):
        search(record, "!!!")


def test_current_hints_use_latest_confirmations_and_ignore_candidates():
    record = course(
        (ElementKind.HEADING, "Accounting"),
        (ElementKind.PARAGRAPH, "Depreciation: asset cost.\nCost Volume Profit (CVP)"),
    )
    confirm(record, "glossary", 0, "Old term", "old value")
    confirm(record, "glossary", 0, "New term", "new value")
    hints = LexicalCourseRetriever().phrases(record)
    assert hints.phrases == ["New term", "Accounting"]
    confirm(record, "acronyms", 0, "CVP", "Cost Volume Profit")
    hints = LexicalCourseRetriever().phrases(record)
    assert hints.phrases == ["New term", "CVP", "Cost Volume Profit", "Accounting"]
    assert hints.course_version == record.version
    assert hints.content_fingerprint == record.original_pack.content_fingerprint
    assert "Depreciation" in record.original_pack.asr_phrase_hints


def test_hint_budget_dedup_and_long_values_are_explicit():
    record = course(
        *[(ElementKind.HEADING, f"Heading {i}") for i in range(202)],
        (ElementKind.PARAGRAPH, "Cost Volume Profit (CVP)"),
    )
    confirm(record, "acronyms", 0, "ＣＶＰ", "x" * 121)
    result = LexicalCourseRetriever().phrases(record)
    assert result.phrases[0] == "ＣＶＰ"
    assert len(result.phrases) == 200
    assert set(result.warnings) == {"long_phrase_skipped", "phrase_hints_truncated"}
    confirm(record, "acronyms", 0, "heading 0", "Heading 0")
    result = LexicalCourseRetriever().phrases(record)
    assert len([p for p in result.phrases if p.lower() == "heading 0"]) == 1


def test_api_version_validation_missing_course_and_course_scope(tmp_path):
    repository = SQLiteCourseRepository(tmp_path / "courses.sqlite3")
    record = course((ElementKind.PARAGRAPH, "Depreciation: asset cost."))
    repository.save(record.original_pack)
    other = course((ElementKind.PARAGRAPH, "Velocity: distance per time."))
    repository.save(other.original_pack)
    app.dependency_overrides[get_course_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            url = f"/api/v1/courses/{record.original_pack.course_id}"
            payload = {"query": "Depreciation", "expected_version": 1, "include_candidates": True}
            response = client.post(url + "/search", json=payload)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["hits"][0]["original_label"] == "Depreciation"
            assert (
                client.post(url + "/search", json=dict(payload, query="Velocity")).json()["hits"]
                == []
            )
            for changes in [
                {"query": "  "},
                {"query": "!"},
                {"query": "a" * 301},
                {"limit": 21},
                {"expected_version": 0},
                {"evidence": []},
            ]:
                assert (
                    client.post(url + "/search", json=dict(payload, **changes)).status_code == 422
                )
            assert (
                client.post(url + "/search", json=dict(payload, expected_version=2)).status_code
                == 409
            )
            assert client.get(url + "/phrases?expected_version=2").status_code == 409
            assert client.get(url + "/phrases?expected_version=1").json()["phrases"] == []
            assert client.post(f"/api/v1/courses/{uuid4()}/search", json=payload).status_code == 404
            assert (
                client.get(f"/api/v1/courses/{uuid4()}/phrases?expected_version=1").status_code
                == 404
            )
    finally:
        app.dependency_overrides.pop(get_course_repository)

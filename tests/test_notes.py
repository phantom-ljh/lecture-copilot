import hashlib
import json
import random
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lecture_copilot.api.notes import get_notes_service
from lecture_copilot.asr.models import CourseBinding, TimestampRecovery, TranscriptionResult
from lecture_copilot.main import app
from lecture_copilot.notes.models import NotesRequest, TimeRange
from lecture_copilot.notes.service import ExtractiveNotesService, validate_notes


def transcript(texts=None):
    texts = texts or [
        " Depreciation means allocation of asset cost.",
        " It is not a cash payment of $2,000.",
        " The useful life is five years.",
        " Fixed costs remain constant within the relevant range.",
        " Contribution margin means revenue minus variable costs.",
        " Remember the tax allowance differs from depreciation.",
    ]
    return TranscriptionResult(
        source={"filename": "lecture.wav", "size_bytes": 1000, "sha256": "a" * 64},
        engine="fixture",
        model_name="fixture",
        language="en",
        duration_seconds=30,
        inference_seconds=0.1,
        raw_text="".join(texts),
        segments=[
            {"start_seconds": i * 5, "end_seconds": i * 5 + 5, "text": t}
            for i, t in enumerate(texts)
        ],
    )


def extract(value=None, **kwargs):
    request = NotesRequest(transcript=value or transcript(), **kwargs)
    result = ExtractiveNotesService().extract(request)
    validate_notes(result, request)
    return request, result


def test_extracts_exact_originals_with_stable_time_coverage_and_identity():
    request, result = extract(max_highlights=3)
    assert result == ExtractiveNotesService().extract(request)
    assert len(result.highlights) == 3
    assert [h.segment_index // 2 for h in result.highlights] == [0, 1, 2]
    assert result.eligible_segment_count == 6 and result.omitted_segment_count == 3
    assert (
        result.source_text_sha256
        == hashlib.sha256(request.transcript.raw_text.encode()).hexdigest()
    )
    assert result.request_id == request.request_id
    for h in result.highlights:
        original = request.transcript.segments[h.segment_index]
        assert (h.text, h.start_seconds, h.end_seconds) == (
            original.text,
            original.start_seconds,
            original.end_seconds,
        )
    assert request.transcript.corrected_text is None
    assert result.warnings == ["asr_unverified", "extractive_selection"]


def test_catchup_preserves_negation_amounts_and_boundary_segments():
    request, result = extract(time_range=TimeRange(start_seconds=6, end_seconds=14))
    assert [h.segment_index for h in result.highlights] == [1, 2]
    assert result.highlights[0].text == " It is not a cash payment of $2,000."
    assert all(h.crosses_requested_boundary for h in result.highlights)
    assert result.highlights[0].start_seconds == 5 and result.highlights[1].end_seconds == 15
    assert "range_boundary_segments" in result.warnings
    assert request.transcript.raw_text.endswith(" differs from depreciation.")


def test_half_open_range_point_segments_and_overlap_are_explicit():
    value = transcript()
    value.segments[1].end_seconds = value.segments[1].start_seconds
    _, result = extract(value, time_range=TimeRange(start_seconds=5, end_seconds=10))
    assert [h.segment_index for h in result.highlights] == [1]
    assert result.highlights[0].start_seconds == result.highlights[0].end_seconds == 5


def test_empty_silence_gap_and_other_languages_do_not_invent_text():
    empty = transcript().model_copy(update={"segments": [], "raw_text": ""})
    _, result = extract(empty)
    assert not result.highlights and "no_speech" in result.warnings
    value = transcript([" 定义：折旧不是现金支出。", " 金额为 $2,000，期限五年。"])
    value.language = "zh"
    _, result = extract(value)
    assert [h.text for h in result.highlights] == [s.text for s in value.segments]
    _, result = extract(value, time_range=TimeRange(start_seconds=20, end_seconds=25))
    assert not result.highlights and "no_segments_in_range" in result.warnings
    assert result.omitted_segment_count == 0


def test_unicode_html_and_repeated_source_segments_are_retained():
    value = transcript([" <img src=x onerror=alert(1)> −2.5 eV.", " same", " same", " e\u0301 🙂"])
    _, result = extract(value)
    assert [h.text for h in result.highlights] == [s.text for s in value.segments]
    assert [h.segment_index for h in result.highlights] == [0, 1, 2, 3]


def test_original_rejected_attempt_is_not_selected_but_recovery_and_course_are_retained():
    value = transcript()
    value.course = CourseBinding(
        course_id=str(uuid4()),
        course_version=2,
        course_name="Accounting",
        content_fingerprint="saved-evidence",
    )
    value.timestamp_recovery = TimestampRecovery(
        original_segments=[
            {"start_seconds": 0, "end_seconds": 32, "text": " rejected hallucination"}
        ],
        original_raw_text=" rejected hallucination",
    )
    request, result = extract(value)
    assert result.course == value.course
    assert "timestamp_recovery" in result.warnings
    assert all("rejected hallucination" not in h.text for h in result.highlights)
    assert request.transcript.timestamp_recovery.original_raw_text == " rejected hallucination"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_highlights": 0},
        {"max_highlights": 13},
        {"max_highlights": 1.5},
        {"time_range": {"start_seconds": 10, "end_seconds": 10}},
        {"time_range": {"start_seconds": -1, "end_seconds": 10}},
        {"time_range": {"start_seconds": 0, "end_seconds": 31}},
        {"time_range": {"start_seconds": float("nan"), "end_seconds": 10}},
        {"time_range": {"start_seconds": 0, "end_seconds": float("inf")}},
    ],
)
def test_request_rejects_invalid_ranges_and_limits(kwargs):
    with pytest.raises(ValidationError):
        NotesRequest(transcript=transcript(), **kwargs)


@pytest.mark.parametrize(
    "tamper",
    [
        "text",
        "time",
        "hash",
        "audio",
        "index",
        "order",
        "duplicate",
        "range",
        "count",
        "warnings",
        "request_id",
        "empty",
    ],
)
def test_faulty_extractor_cannot_return_unverified_content(tamper):
    request, result = extract()
    if tamper == "text":
        result.highlights[0].text = "invented knowledge"
    if tamper == "time":
        result.highlights[0].end_seconds += 0.5
    if tamper == "hash":
        result.source_text_sha256 = "b" * 64
    if tamper == "audio":
        result.source = result.source.model_copy(update={"sha256": "b" * 64})
    if tamper == "index":
        result.highlights[0].segment_index = 4999
    if tamper == "order":
        result.highlights.reverse()
    if tamper == "duplicate":
        result.highlights[1] = result.highlights[0]
    if tamper == "range":
        result.time_range = TimeRange(start_seconds=0, end_seconds=29)
    if tamper == "count":
        result.omitted_segment_count += 1
    if tamper == "warnings":
        result.warnings = []
    if tamper == "request_id":
        result.request_id = uuid4()
    if tamper == "empty":
        result.highlights = []
    with pytest.raises(ValueError):
        validate_notes(result, request)


def test_api_privacy_validation_and_faulty_provider_failure():
    value = transcript()
    client = TestClient(app)
    response = client.post(
        "/api/v1/notes/extract", json={"transcript": value.model_dump(mode="json")}
    )
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["highlights"][1]["text"] == value.segments[1].text
    bad = value.model_dump(mode="json")
    bad["segments"][0]["end_seconds"] = 99
    response = client.post("/api/v1/notes/extract", json={"transcript": bad})
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert "Depreciation" not in response.text and "input" not in response.json()["detail"][0]

    class Faulty:
        def extract(self, request):
            result = ExtractiveNotesService().extract(request)
            result.highlights[0].text = "invented knowledge"
            return result

    app.dependency_overrides[get_notes_service] = lambda: Faulty()
    try:
        response = client.post(
            "/api/v1/notes/extract", json={"transcript": value.model_dump(mode="json")}
        )
        assert response.status_code == 502 and response.headers["cache-control"] == "no-store"
        assert "invented knowledge" not in response.text
    finally:
        app.dependency_overrides.pop(get_notes_service)


def test_sparse_time_buckets_still_return_requested_count_and_stable_ties():
    value = transcript([" x", " x", " x", " x", " x", " x"])
    for segment in value.segments:
        segment.start_seconds = 0
        segment.end_seconds = 1
    _, result = extract(value, max_highlights=3)
    assert [h.segment_index for h in result.highlights] == [0, 1, 2]


def test_maximum_domain_budget_is_supported_without_quadratic_pair_comparison():
    count = 5000
    value = transcript().model_copy(
        update={
            "raw_text": " cost" * count,
            "segments": [
                transcript()
                .segments[0]
                .model_copy(
                    update={
                        "start_seconds": i * 300 / count,
                        "end_seconds": (i + 1) * 300 / count,
                        "text": " cost",
                    }
                )
                for i in range(count)
            ],
            "duration_seconds": 300,
        }
    )
    value = TranscriptionResult.model_validate(value.model_dump())
    _, result = extract(value, max_highlights=12)
    assert len(result.highlights) == 12 and result.omitted_segment_count == 4988


def test_api_keeps_independent_source_snapshot_before_calling_replaceable_extractor():
    class Mutating:
        def extract(self, request):
            request.transcript.source.sha256 = "b" * 64
            return ExtractiveNotesService().extract(request)

    app.dependency_overrides[get_notes_service] = lambda: Mutating()
    try:
        response = TestClient(app).post(
            "/api/v1/notes/extract", json={"transcript": transcript().model_dump(mode="json")}
        )
        assert response.status_code == 502 and response.headers["cache-control"] == "no-store"
    finally:
        app.dependency_overrides.pop(get_notes_service)


def test_invalid_unicode_rejected_without_echoing_private_text():
    value = transcript().model_dump(mode="json")
    value["raw_text"] = value["segments"][0]["text"] = "PRIVATE\ud800"
    value["segments"] = value["segments"][:1]
    response = TestClient(app).post(
        "/api/v1/notes/extract",
        content=json.dumps({"transcript": value}),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422 and "PRIVATE" not in response.text


def test_complete_source_metadata_shares_unicode_and_output_byte_budget():
    value = transcript()
    value.source.filename = '\ud800'
    with pytest.raises(ValidationError, match='Unicode'):
        NotesRequest(transcript=value)


def test_bounded_selection_matches_full_sort_across_dense_sparse_and_tied_inputs(monkeypatch):
    from lecture_copilot.notes import service

    rng = random.Random(20261003)
    optimized = service.nsmallest
    for count in (1, 12, 100, 5000):
        for sparse in (False, True):
            value = transcript().model_copy(update={
                "duration_seconds": 300,
                "segments": [value_segment(rng, i, count, sparse) for i in range(count)],
            })
            value.raw_text = "".join(s.text for s in value.segments)
            for limit in (1, 3, 6, 12):
                request = NotesRequest(transcript=value, max_highlights=limit)
                monkeypatch.setattr(service, "nsmallest", optimized)
                actual = service.ExtractiveNotesService().extract(request)
                monkeypatch.setattr(service, "nsmallest", lambda n, items, key: sorted(items, key=key)[:n])
                assert actual == service.ExtractiveNotesService().extract(request)
                validate_notes(actual, request)


def value_segment(rng, index, count, sparse):
    from lecture_copilot.asr.models import TranscriptSegment

    start = 0 if sparse else index * 300 / count
    return TranscriptSegment(
        start_seconds=start,
        end_seconds=start + min(1, 300 / count),
        text=rng.choice([" same", " Cost means allocation.", " Not $2,000.", " 中文。", " "]),
    )
    value = transcript()
    value.source.filename = 'x' * (2 * 1024 * 1024)
    with pytest.raises(ValidationError, match='2 MiB'):
        NotesRequest(transcript=value)

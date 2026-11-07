"""Explicit lesson scopes must survive validation, persistence and worker handoff."""
import subprocess

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_asr_hints import reviewed_course
from test_capture_decoding import HintASR
from test_capture_live import append, opened
from test_capture_transcripts import closed_capture
from test_courses import saved_client  # noqa: F401

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.asr.hints import build_decoding_hints
from lecture_copilot.asr.models import ASRHintReference
from lecture_copilot.capture.live import StartLive
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.courses.models import ReviewRequest
from lecture_copilot.main import app


def refs(*indices):
    return [ASRHintReference(category="glossary", item_index=i) for i in indices]


def test_scope_excludes_unrelated_labels_and_preserves_source_order(saved_client):  # noqa: F811
    client, _ = saved_client
    course = reviewed_course(client, [f"Term{i}" for i in range(20)])
    hints = build_decoding_hints(course, refs(19, 3))
    assert hints.prompt == "Term3, Term19"
    assert [p.item_index for p in hints.phrases] == [3, 19]
    assert hints.omitted_count == 0
    assert hints.course.course_version == course.version
    assert build_decoding_hints(course, refs(3, 19)) == hints
    assert len(build_decoding_hints(course).phrases) == 16  # Legacy API remains explicit opt-in.


@pytest.mark.parametrize("labels,indices", [
    (["A"], []), (["A"], [0, 0]), (["A"], [1]),
    ([f"T{i}" for i in range(17)], list(range(17))),
    (["Asset", "ＡＳＳＥＴ"], [0, 1]), (["X" * 121], [0]),
    (["x\x00"], [0]), ([str(i) * 110 for i in range(4)], [0, 1, 2, 3]),
])
def test_explicit_scope_never_silently_trims_or_substitutes(saved_client, labels, indices):  # noqa: F811
    client, _ = saved_client
    with pytest.raises(ValueError):
        build_decoding_hints(reviewed_course(client, labels), refs(*indices))


def test_unconfirmed_and_invalid_references_rejected(saved_client):  # noqa: F811
    client, _ = saved_client
    course = reviewed_course(client, ["Asset", "Liability"])
    course.history.pop()
    with pytest.raises(ValueError, match="unconfirmed"):
        build_decoding_hints(course, refs(1))
    for value in [True, -1, "0"]:
        with pytest.raises(ValidationError):
            ASRHintReference(category="glossary", item_index=value)
    with pytest.raises(ValidationError):
        StartLive(hint_items=refs(0))
    with pytest.raises(ValidationError):
        ASRHintReference(category="topics", item_index=0)


@pytest.mark.parametrize("live", [False, True])
def test_scoped_api_version_lock_restart_and_service_handoff(saved_client, tmp_path, live):  # noqa: F811
    client, courses = saved_client
    course = reviewed_course(client, ["Asset", "Liability"])
    saved = courses.save(course.original_pack)
    for item in course.history:
        saved = courses.review(saved.original_pack.course_id, ReviewRequest(
            expected_version=saved.version, category=item.category, item_index=item.item_index,
            label=item.label, value=item.value))
    repository = SQLiteCaptureRepository(tmp_path / 'scope.db')
    app.dependency_overrides[get_capture_repository] = lambda: repository
    capture = opened(repository) if live else closed_capture(repository)
    if live:
        append(repository, capture, 0)
    url = f'/api/v1/captures/{capture.capture_id}/' + ('live-plan' if live else 'decoding-hints')
    request = {"course_id": str(saved.original_pack.course_id), "course_version": saved.version,
                   "hint_items": [{"category": 'glossary', "item_index": 1}]}
    if live:
        request.update(use_course_hints=True, summarize_chinese=False)
    assert client.post(url, json={**request, 'course_version': 1}).status_code == 409
    for items in [[], [{"category": 'glossary', "item_index": 2}], request['hint_items'] * 2]:
        assert client.post(url, json={**request, 'hint_items': items}).status_code == 422
        assert repository.load(capture.capture_id).decoding_hints is None
    response = client.post(url, json=request)
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert [p['text'] for p in response.json()['decoding_hints']['phrases']] == ['Liability']
    assert client.post(url, json={**request, 'hint_items': [{"category": 'glossary', "item_index": 0}]}).status_code == 409
    restarted = SQLiteCaptureRepository(repository.path)
    service = HintASR()
    result = transcribe_chunk(restarted, service, capture.capture_id, 0, 'en')
    assert result.result.decoding_hints.prompt == 'Liability'
    assert service.hints[0] == restarted.load(capture.capture_id).decoding_hints


def test_hint_picker_selection_and_course_switch():
    result = subprocess.run(['node', 'tests/js/course_hint_picker.cjs'], capture_output=True,
                            text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_picker_is_served_and_wired():
    with TestClient(app) as client:
        assert client.get('/assets/course-hint-picker.js').status_code == 200
        assert 'id="course-hint-options"' in client.get('/').text

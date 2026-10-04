"""Real extractor API behind a fixture ASR, plus hostile/late response checks."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    pytest.skip("Enable RUN_BROWSER_TESTS=1 for browser tests", allow_module_level=True)

from test_ui_browser import page as browser_page
from test_ui_browser import playwright
from test_ui_browser import server as browser_server

from lecture_copilot.notes.models import NotesRequest
from lecture_copilot.notes.service import ExtractiveNotesService

page = browser_page
server = browser_server


def source_data():
    texts = [
        " Depreciation means allocation of asset cost.",
        " It is not a cash payment of $2,000.",
        ' <img src=x onerror="window.injected=1"> 中文 e\u0301 −2.5 eV.',
    ]
    return {
        "engine": "fixture",
        "model_name": "fixture",
        "language": "en",
        "duration_seconds": 30,
        "inference_seconds": 0.1,
        "course": None,
        "source": {"filename": "fixture.wav", "size_bytes": 1000, "sha256": "a" * 64},
        "raw_text": "".join(texts),
        "corrected_text": None,
        "segments": [
            {"start_seconds": i * 5, "end_seconds": (i + 1) * 5, "text": t}
            for i, t in enumerate(texts)
        ],
    }


def prepare_notes_ui(page):
    page.route(
        "**/ui/config", lambda r: r.fulfill(json={**r.fetch().json(), "asr_available": True})
    )
    page.reload()
    page.route("**/audio/transcribe", lambda r: r.fulfill(json=source_data()))
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#notes-button")).to_be_enabled()


def fixture_result(payload):
    return (
        ExtractiveNotesService()
        .extract(NotesRequest.model_validate(payload))
        .model_dump(mode="json")
    )


def test_real_notes_api_html_safe_export_and_recording_seek(page):
    prepare_notes_ui(page)
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.locator(".note-card").count() == 3
    assert page.locator(".note-card img").count() == 0
    assert (
        page.locator(".note-card blockquote").nth(1).text_content()
        == source_data()["segments"][1]["text"]
    )
    with page.expect_download() as downloaded:
        page.locator("#notes-download").click()
    bundle = json.loads(Path(downloaded.value.path()).read_text())
    assert bundle["source_transcript"] == source_data()
    assert bundle["notes"]["source"]["sha256"] == "a" * 64
    assert bundle["notes"]["highlights"][2]["text"] == source_data()["segments"][2]["text"]
    page.evaluate("""() => {
      window.seekEvents = [];
      const player = document.getElementById('audio-player');
      player.addEventListener('seeking', () => window.seekEvents.push(player.currentTime));
    }""")
    page.locator(".note-card button").first.click()
    page.wait_for_function("() => window.seekEvents.length > 0")
    assert page.evaluate("window.seekEvents[0]") == 0
    assert page.locator("#transcript-text").text_content() == source_data()["raw_text"]


def test_real_catchup_boundary_gap_and_changed_range_invalidates_export(page):
    prepare_notes_ui(page)
    page.locator("#notes-mode").select_option("range")
    page.locator("#notes-start").fill("6")
    page.locator("#notes-end").fill("14")
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.locator(".note-card").count() == 2
    playwright.expect(page.locator("#notes-warnings")).to_contain_text("跨出所选时段")
    assert "$2,000" in page.locator(".note-card").first.text_content()
    page.locator("#notes-start").fill("20")
    playwright.expect(page.locator("#notes-output")).to_be_hidden()
    page.locator("#notes-end").fill("25")
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.locator(".note-card").count() == 0
    playwright.expect(page.locator("#notes-warnings")).to_contain_text("不代表录音中没有声音")


@pytest.mark.parametrize("tamper", ["text", "time", "source", "index", "warnings"])
def test_browser_rejects_tampered_notes_even_with_valid_http_status(page, tamper):
    prepare_notes_ui(page)

    def reply(route):
        result = fixture_result(route.request.post_data_json)
        if tamper == "text":
            result["highlights"][0]["text"] = "invented knowledge"
        if tamper == "time":
            result["highlights"][0]["end_seconds"] = 99
        if tamper == "source":
            result["source_text_sha256"] = "b" * 64
        if tamper == "index":
            result["highlights"][0]["segment_index"] = 4999
        if tamper == "warnings":
            result["warnings"] = []
        route.fulfill(json=result)

    page.route("**/notes/extract", reply)
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-status")).to_contain_text("校验失败")
    playwright.expect(page.locator("#notes-output")).to_be_hidden()
    assert page.locator("#transcript-text").text_content() == source_data()["raw_text"]


@pytest.mark.parametrize("action", ["cancel", "range", "language", "clear"])
def test_notes_ignores_late_response_after_invalidation(page, action):
    prepare_notes_ui(page)
    page.evaluate("""() => {
      const original = window.fetch;
      window.pendingNotes = [];
      window.fetch = (url, options) => String(url).endsWith('/notes/extract')
        ? new Promise(resolve => window.pendingNotes.push({payload: JSON.parse(options.body), resolve}))
        : original(url, options);
    }""")
    page.locator("#notes-button").click()
    page.wait_for_function("() => window.pendingNotes.length === 1")
    payload = page.evaluate("window.pendingNotes[0].payload")
    if action == "cancel":
        page.locator("#notes-cancel").click()
    if action == "range":
        page.locator("#notes-count").select_option("3")
    if action == "language":
        page.locator("#transcript-language").select_option("auto")
    if action == "clear":
        page.locator("#record-clear").click()
    page.evaluate(
        "data => window.pendingNotes[0].resolve({ok: true, json: async () => data})",
        fixture_result(payload),
    )
    page.wait_for_timeout(60)
    playwright.expect(page.locator("#notes-output")).to_be_hidden()
    assert page.locator(".note-card").count() == 0
    if action in ("cancel", "range"):
        playwright.expect(page.locator("#notes-button")).to_be_enabled()
    else:
        playwright.expect(page.locator("#notes-button")).to_be_disabled()


def test_notes_mobile_wrap_and_service_failure_retry(page):
    page.set_viewport_size({"width": 390, "height": 844})
    prepare_notes_ui(page)
    page.route("**/notes/extract", lambda r: r.fulfill(status=502, json={"detail": "failure"}))
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-status")).to_contain_text("失败")
    playwright.expect(page.locator("#notes-button")).to_be_enabled()
    page.unroute("**/notes/extract")
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_notes_timeout_unlocks_controls_even_when_fetch_ignores_abort(page):
    prepare_notes_ui(page)
    page.clock.install()
    page.evaluate("""() => {
      const original = window.fetch;
      window.pendingNotes = [];
      window.fetch = (url, options) => String(url).endsWith('/notes/extract')
        ? new Promise(resolve => window.pendingNotes.push({payload: JSON.parse(options.body), resolve}))
        : original(url, options);
    }""")
    page.locator("#notes-button").click()
    page.wait_for_function("() => window.pendingNotes.length === 1")
    payload = page.evaluate("window.pendingNotes[0].payload")
    page.clock.fast_forward(10001)
    playwright.expect(page.locator("#notes-status")).to_contain_text("超时")
    playwright.expect(page.locator("#notes-button")).to_be_enabled()
    page.evaluate(
        "data => window.pendingNotes[0].resolve({ok: true, json: async () => data})",
        fixture_result(payload),
    )
    playwright.expect(page.locator("#notes-output")).to_be_hidden()
    assert page.locator(".note-card").count() == 0


def attach_course(page, review_value="reviewed allocation"):
    from test_retrieval import course

    from lecture_copilot.asr.models import CourseBinding
    from lecture_copilot.ingestion.models import ElementKind

    pack = course(
        (ElementKind.PARAGRAPH, 'Depreciation: asset cost <img src=x onerror="window.injected=1">.')
    ).original_pack
    saved = page.request.post(
        page.url.rstrip("/") + "/api/v1/courses", data=pack.model_dump(mode="json")
    ).json()
    reviewed = page.request.patch(
        page.url.rstrip("/") + f"/api/v1/courses/{pack.course_id}/reviews",
        data={
            "expected_version": 1,
            "category": "glossary",
            "item_index": 0,
            "label": "Depreciation",
            "value": review_value,
        },
    ).json()
    data = source_data()
    data["course"] = CourseBinding(
        course_id=pack.course_id,
        course_name=pack.course_name,
        course_version=reviewed["version"],
        content_fingerprint=pack.content_fingerprint,
    ).model_dump(mode="json")
    page.route("**/audio/transcribe", lambda r: r.fulfill(json=data))
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#notes-course")).to_be_enabled()
    return data, saved["original_pack"]["course_id"]


def test_linked_course_quotes_pages_and_export_use_actual_saved_course(page):
    prepare_notes_ui(page)
    data, _ = attach_course(page, "reviewed allocation " + "LONG" * 200)
    page.locator("#notes-course").check()
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    detail = page.locator(".note-card details").first
    detail.locator("summary").click()
    playwright.expect(detail).to_contain_text("reviewed allocation")
    playwright.expect(detail).to_contain_text("页 2")
    playwright.expect(detail).to_contain_text("页 3")
    assert detail.locator("img").count() == 0
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    with page.expect_download() as download:
        page.locator("#notes-download").click()
    bundle = json.loads(Path(download.value.path()).read_text())
    assert bundle["source_transcript"] == data
    links = bundle["notes"]["course_links"]
    assert links["course"] == data["course"]
    assert "<img" in links["segments"][0]["matches"][0]["evidence"][0]["quote"]
    assert links["sources"][0]["source"]["filename"] == "course.docx"


def test_changed_course_version_rejects_links_but_plain_excerpt_remains_available(page):
    prepare_notes_ui(page)
    _, course_id = attach_course(page)
    page.request.patch(
        page.url.rstrip("/") + f"/api/v1/courses/{course_id}/reviews",
        data={
            "expected_version": 2,
            "category": "glossary",
            "item_index": 0,
            "label": "Depreciation",
            "value": "new review",
        },
    )
    page.locator("#notes-course").check()
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-status")).to_contain_text("课程版本已变化")
    playwright.expect(page.locator("#notes-output")).to_be_hidden()
    page.locator("#notes-course").uncheck()
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.locator(".note-card details").count() == 0


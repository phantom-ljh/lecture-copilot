"""Chromium flow tests, explicitly enabled with RUN_BROWSER_TESTS=1."""

import json
import os
import socket
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    pytest.skip("Enable RUN_BROWSER_TESTS=1 for browser tests", allow_module_level=True)
playwright = pytest.importorskip("playwright.sync_api")
from docx import Document


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        port = connection.getsockname()[1]
    address = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "lecture_copilot.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env={
            **os.environ,
            "LECTURE_COPILOT_COURSE_DATABASE_PATH": str(
                tmp_path_factory.mktemp("courses") / "courses.sqlite3"
            ),
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                with urlopen(address + "/ui/config", timeout=1):
                    break
            except OSError:
                if process.poll() is not None:
                    pytest.fail("UI server exited during startup")
                time.sleep(0.1)
        else:
            pytest.fail("UI server did not start")
        yield address
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.fixture
def page(server):
    errors = []
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(
            headless=True,
            executable_path=os.environ.get("BROWSER_EXECUTABLE"),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(server)
        playwright.expect(page.locator("#build-button")).to_be_enabled()
        yield page
        browser.close()
    assert errors == []


def course_file() -> bytes:
    output = BytesIO()
    doc = Document()
    doc.add_heading("Management Accounting", 0)
    doc.add_paragraph("Depreciation: allocation of asset cost.\nCost Volume Profit (CVP)")
    doc.add_paragraph('Markup: <img src=x onerror="window.injected=1">')
    doc.save(output)
    return output.getvalue()


def upload(page, files) -> None:
    page.locator("#course-name").fill("Management Accounting")
    page.locator("#files").set_input_files(files)
    page.locator("#build-button").click()


def test_real_upload_review_search_export_and_invalidation(page) -> None:
    upload(
        page,
        [
            {
                "name": "context.docx",
                "mimeType": "application/octet-stream",
                "buffer": course_file(),
            },
            {
                "name": "broken.pdf",
                "mimeType": "application/pdf",
                "buffer": b"%PDF-1.7 invalid body",
            },
        ],
    )
    playwright.expect(page.locator("#results")).to_be_visible(timeout=90000)
    playwright.expect(page.locator("#rejections")).to_contain_text("broken.pdf")
    page.get_by_role("button", name="术语 2", exact=True).click()
    playwright.expect(page.locator("#result-list")).to_contain_text("Depreciation")
    playwright.expect(page.locator("#result-list")).to_contain_text("待确认")
    page.locator("#search").fill("asset")
    playwright.expect(page.locator(".result-card")).to_have_count(1)
    page.locator("summary").click()
    playwright.expect(page.locator("blockquote")).to_contain_text("Depreciation: allocation")
    page.locator("#search").fill("")
    assert page.locator("#result-list img").count() == 0
    assert page.evaluate("window.injected") is None
    with page.expect_download() as downloaded:
        page.locator("#export-button").click()
    exported = json.loads(Path(downloaded.value.path()).read_text())
    assert exported["course_name"] == "Management Accounting"
    assert exported["glossary"][0]["term"] == "Depreciation"
    page.locator("#course-name").fill("New course")
    playwright.expect(page.locator("#results")).to_be_hidden()
    playwright.expect(page.locator("#export-button")).to_be_disabled()


def test_client_validation_and_mobile_layout(page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    upload(page, {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"unsupported"})
    playwright.expect(page.locator("#status")).to_contain_text("格式不支持")
    playwright.expect(page.locator("#results")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="移除 notes.txt").click()
    assert page.locator("#file-list li").count() == 0


def test_context_failure_is_recoverable_and_does_not_show_stale_results(page) -> None:
    page.route(
        "**/context/build", lambda route: route.fulfill(status=500, json={"detail": "error"})
    )
    upload(
        page,
        {"name": "context.docx", "mimeType": "application/octet-stream", "buffer": course_file()},
    )
    playwright.expect(page.locator("#status")).to_contain_text("服务暂时无法", timeout=90000)
    playwright.expect(page.locator("#build-button")).to_be_enabled()
    playwright.expect(page.locator("#results")).to_be_hidden()
    playwright.expect(page.locator("#export-button")).to_be_disabled()


def test_cancel_ignores_late_responses(page) -> None:
    # Simulate a response provider that ignores AbortSignal, to exercise generation guards.
    page.evaluate("""() => {
      const original = window.fetch.bind(window);
      window.fetch = (url, options) => String(url).endsWith('/ingestion/parse')
        ? new Promise(resolve => { window.releaseParse = () => resolve(new Response(
            JSON.stringify({parsed: [], rejected: []}), {status: 200}
          )); }) : original(url, options);
    }""")
    upload(
        page, {"name": "pending.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.7 pending"}
    )
    playwright.expect(page.locator("#cancel-button")).to_be_visible()
    page.locator("#cancel-button").click()
    playwright.expect(page.locator("#status")).to_contain_text("已取消等待")
    playwright.expect(page.locator("#build-button")).to_be_enabled()
    page.evaluate("window.releaseParse()")
    playwright.expect(page.locator("#status")).to_contain_text("已取消等待")
    playwright.expect(page.locator("#results")).to_be_hidden()


def test_saved_course_edit_survives_refresh_and_exports_original(page):
    upload(
        page,
        {"name": "course.docx", "mimeType": "application/octet-stream", "buffer": course_file()},
    )
    playwright.expect(page.locator("#results")).to_be_visible(timeout=90000)
    page.locator("#save-button").click()
    playwright.expect(page.locator("#save-button")).to_contain_text("版本 1")
    page.get_by_role("button", name="术语 2", exact=True).click()
    form = page.locator(".review-form").first
    form.locator("input").fill("Reviewed Depreciation")
    form.locator("textarea").fill("A confirmed allocation definition")
    form.get_by_role("button", name="确认此条目").click()
    playwright.expect(page.locator("#save-button")).to_contain_text("版本 2")
    page.reload()
    playwright.expect(page.locator("#build-button")).to_be_enabled()
    page.locator("#saved-courses").select_option(label="Management Accounting · 版本 2")
    page.locator("#load-button").click()
    playwright.expect(page.locator("#results")).to_be_visible()
    page.get_by_role("button", name="术语 2", exact=True).click()
    playwright.expect(page.locator("#result-list")).to_contain_text("Reviewed Depreciation")
    playwright.expect(page.locator("#result-list")).to_contain_text("已确认")
    page.locator(".result-card").first.locator("details").first.locator("summary").click()
    playwright.expect(page.locator("blockquote").first).to_contain_text(
        "Depreciation: allocation of asset cost"
    )
    with page.expect_download() as downloaded:
        page.locator("#export-button").click()
    exported = json.loads(Path(downloaded.value.path()).read_text())
    assert exported["original_pack"]["glossary"][0]["term"] == "Depreciation"
    assert exported["history"][0]["label"] == "Reviewed Depreciation"
    assert exported["version"] == 2
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    # Another page commits first; the visible draft must not overwrite its change.
    course_id = exported["original_pack"]["course_id"]
    response = page.request.patch(
        f"{page.url.rstrip('/')}/api/v1/courses/{course_id}/reviews",
        data={
            "expected_version": 2,
            "category": "glossary",
            "item_index": 0,
            "label": "Other page",
            "value": "Other page confirmed value",
        },
    )
    assert response.status == 200
    form = page.locator(".review-form").first
    form.locator("textarea").fill("My conflicting draft")
    form.get_by_role("button", name="保存修改并确认").click()
    playwright.expect(page.locator("#status")).to_contain_text("其他页面修改")
    playwright.expect(form.locator("textarea")).to_have_value("My conflicting draft")
    latest = page.request.get(f"{page.url.rstrip('/')}/api/v1/courses/{course_id}").json()
    assert latest["version"] == 3
    assert latest["history"][-1]["value"] == "Other page confirmed value"


def test_course_retrieval_candidates_latest_review_quotes_and_hints(page):
    upload(
        page,
        {"name": "retrieval.docx", "mimeType": "application/octet-stream", "buffer": course_file()},
    )
    playwright.expect(page.locator("#results")).to_be_visible(timeout=90000)
    playwright.expect(page.locator("#retrieval-panel")).to_be_hidden()
    page.locator("#save-button").click()
    playwright.expect(page.locator("#retrieval-panel")).to_be_visible()
    page.locator("#retrieval-query").fill("asset cost")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("未找到匹配")
    page.locator("#include-candidates").check()
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-results")).to_contain_text("Depreciation")
    playwright.expect(page.locator("#retrieval-results")).to_contain_text("待确认")
    page.get_by_role("button", name="术语 2", exact=True).click()
    form = page.locator(".review-form").first
    form.locator("input").fill("Amortization")
    form.locator("textarea").fill("A revised definition")
    form.get_by_role("button", name="确认此条目").click()
    playwright.expect(page.locator("#save-button")).to_contain_text("版本 2")
    playwright.expect(page.locator("#retrieval-results .result-card")).to_have_count(0)
    page.locator("#retrieval-query").fill("amortization")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-results")).to_contain_text("Amortization")
    playwright.expect(page.locator("#retrieval-results")).to_contain_text("已确认")
    page.locator("#retrieval-results summary").click()
    playwright.expect(page.locator("#retrieval-results blockquote")).to_contain_text(
        "Depreciation: allocation of asset cost"
    )
    page.locator("#phrases-button").click()
    playwright.expect(page.locator("#current-phrases")).to_contain_text("Amortization")
    playwright.expect(page.locator("#current-phrases")).not_to_contain_text("Depreciation")
    playwright.expect(page.locator("#current-phrases")).not_to_contain_text("Markup")
    page.locator("#retrieval-query").fill("Depreciation")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("未找到匹配")
    page.locator("#retrieval-query").fill("Markup")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-results")).to_contain_text("<img")
    assert page.locator("#retrieval-results img").count() == 0
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator("#course-name").fill("New workspace")
    playwright.expect(page.locator("#retrieval-panel")).to_be_hidden()


def test_cancelled_retrieval_cannot_replace_a_new_query(page):
    upload(
        page,
        {
            "name": "cancel-search.docx",
            "mimeType": "application/octet-stream",
            "buffer": course_file(),
        },
    )
    playwright.expect(page.locator("#results")).to_be_visible(timeout=90000)
    page.locator("#save-button").click()
    playwright.expect(page.locator("#retrieval-panel")).to_be_visible()
    page.evaluate("""() => {
      const original = window.fetch.bind(window); let first = true;
      window.fetch = (url, options) => {
        if (String(url).endsWith('/search') && first) {
          first = false;
          return new Promise(resolve => { window.releaseSearch = () => resolve(new Response(
            JSON.stringify({course_version: 1, total_matches: 1, hits: [{label: 'LATE',
              value: 'stale response', category: 'glossary', status: 'candidate',
              matched_tokens: ['late'], evidence: []}]}), {status: 200}
          )); });
        }
        return original(url, options);
      };
    }""")
    page.locator("#retrieval-query").fill("Depreciation")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("正在查询")
    page.locator("#cancel-button").click()
    page.locator("#retrieval-query").fill("unrelatedword")
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("未找到匹配")
    page.evaluate("window.releaseSearch()")
    playwright.expect(page.locator("#retrieval-results .result-card")).to_have_count(0)
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("未找到匹配")
    # A revision committed elsewhere invalidates the visible snapshot rather than mixing sources.
    page.route("**/search", lambda route: route.fulfill(status=409, json={"detail": "changed"}))
    page.locator("#retrieval-button").click()
    playwright.expect(page.locator("#status")).to_contain_text("其他页面修改")
    playwright.expect(page.locator("#retrieval-summary")).to_contain_text("查询未完成")
    playwright.expect(page.locator("#retrieval-button")).to_be_enabled()

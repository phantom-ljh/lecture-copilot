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
def server():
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

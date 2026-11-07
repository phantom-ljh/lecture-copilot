"""Chromium flow tests, explicitly enabled with RUN_BROWSER_TESTS=1."""

import base64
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
            "LECTURE_COPILOT_SESSION_DATABASE_PATH": str(tmp_path_factory.mktemp("sessions") / "sessions.sqlite3"),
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
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
            ],
        )
        context = browser.new_context(viewport={"width": 1440, "height": 1100})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        # Existing cross-feature contracts exercise the explicit expanded workspace.
        page.on("domcontentloaded", lambda: page.locator('[data-workspace-target="all"]').click())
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
    page.locator("#result-list summary").click()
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


def test_real_media_recorder_playback_download_metadata_and_release(page):
    page.evaluate("""() => {
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async options => {
        window.lastStream = await original(options); return window.lastStream;
      };
      window.dispatchEvent(new CustomEvent('course-snapshot', {detail: {
        course_id: '00000000-0000-0000-0000-000000000001', course_name: 'Test Accounting',
        course_version: 2, content_fingerprint: 'a'.repeat(64),
      }}));
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-status")).to_contain_text("正在录音")
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.evaluate("window.dispatchEvent(new CustomEvent('course-snapshot', {detail: null}))")
    playwright.expect(page.locator("#audio-course")).to_contain_text("版本 2")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    assert page.evaluate(
        "window.lastStream.getTracks().every(track => track.readyState === 'ended')"
    )
    with page.expect_download() as downloaded:
        page.locator("#audio-download").click()
    audio_bytes = Path(downloaded.value.path()).read_bytes()
    assert len(audio_bytes) > 0
    decoded = page.evaluate(
        """async data => {
      const buffer = Uint8Array.from(atob(data), char => char.charCodeAt(0)).buffer;
      const context = new AudioContext();
      try { const audio = await context.decodeAudioData(buffer); return {length: audio.length, duration: audio.duration}; }
      finally { await context.close(); }
    }""",
        base64.b64encode(audio_bytes).decode(),
    )
    assert decoded["length"] > 0 and decoded["duration"] > 0
    assert downloaded.value.suggested_filename.endswith(".webm")
    with page.expect_download() as downloaded:
        page.locator("#audio-metadata").click()
    metadata = json.loads(Path(downloaded.value.path()).read_text())
    assert metadata["course"]["course_version"] == 2
    assert metadata["course"]["course_name"] == "Test Accounting"
    assert metadata["size_bytes"] > 0 and metadata["elapsed_ms"] > 0
    assert metadata["stop_reason"] == "manual"
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#audio-output")).to_be_hidden()
    playwright.expect(page.locator("#record-start")).to_be_enabled()


def test_permission_denial_and_cancel_release_late_microphone(page):
    page.evaluate("""() => {
      navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('denied', 'NotAllowedError'));
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-status")).to_contain_text("权限被拒绝")
    playwright.expect(page.locator("#record-start")).to_be_enabled()
    page.evaluate("""() => {
      navigator.mediaDevices.getUserMedia = () => new Promise(resolve => {
        window.releasePermission = () => resolve({getTracks: () => [{stop: () => {window.trackReleased = true;}}]});
      });
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#record-stop")).to_have_text("取消等待")
    page.locator("#record-stop").click()
    page.evaluate("window.releasePermission()")
    page.wait_for_function("() => window.trackReleased === true")
    playwright.expect(page.locator("#audio-output")).to_be_hidden()
    playwright.expect(page.locator("#record-start")).to_be_enabled()


@pytest.mark.parametrize("scenario", ["duration", "device", "device_inactive", "error", "oversize"])
def test_recorder_limits_and_device_failures_release_tracks(page, scenario):
    page.clock.install()
    page.evaluate("""() => {
      window.track = {readyState: 'live', onended: null, stop() {this.readyState = 'ended';}};
      navigator.mediaDevices.getUserMedia = async () => ({
        getTracks: () => [window.track], getAudioTracks: () => [window.track],
      });
      window.MediaRecorder = class {
        static isTypeSupported() {return true;}
        constructor() {this.state = 'inactive'; this.mimeType = 'audio/webm'; window.testRecorder = this;}
        start() {this.state = 'recording';}
        stop() {
          this.state = 'inactive';
          queueMicrotask(() => {
            this.ondataavailable?.({data: new Blob(['test audio'], {type: this.mimeType})});
            this.onstop?.();
          });
        }
      };
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-status")).to_contain_text("正在录音")
    if scenario == "duration":
        page.clock.fast_forward(300001)
        playwright.expect(page.locator("#audio-status")).to_contain_text("5 分钟上限")
    elif scenario in ("device", "device_inactive"):
        if scenario == "device_inactive":
            page.evaluate("window.testRecorder.state = 'inactive'")
        page.evaluate("window.track.onended()")
        if scenario == "device_inactive":
            page.evaluate("window.testRecorder.stop()")
        playwright.expect(page.locator("#audio-status")).to_contain_text("设备连接中断")
    elif scenario == "error":
        page.evaluate("window.testRecorder.onerror()")
        playwright.expect(page.locator("#audio-status")).to_contain_text("发生错误")
    else:
        page.evaluate(
            "window.testRecorder.ondataavailable({data: new Blob([new Uint8Array(16 * 1024 * 1024 + 1)])})"
        )
        playwright.expect(page.locator("#audio-status")).to_contain_text("超过 16 MB")
    assert page.evaluate("window.track.readyState") == "ended"
    if scenario in ("error", "oversize"):
        playwright.expect(page.locator("#audio-output")).to_be_hidden()
        playwright.expect(page.locator("#record-start")).to_be_enabled()
    else:
        playwright.expect(page.locator("#audio-output")).to_be_visible()


def enable_transcription_ui(page):
    def configuration(route):
        response = route.fetch()
        route.fulfill(json={**response.json(), "asr_available": True})

    page.route("**/ui/config", configuration)
    page.reload()
    playwright.expect(page.locator("#build-button")).to_be_enabled()
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()


def test_transcription_upload_raw_output_export_and_retry(page):
    uploaded = []

    def transcribe(route):
        uploaded.append(route.request.post_data_buffer)
        route.fulfill(
            json={
                "engine": "fixture",
                "model_name": "test-model",
                "language": "en",
                "duration_seconds": 1.0,
                "inference_seconds": 0.1,
                "raw_text": '<img src=x onerror="window.injected=1">',
                "corrected_text": None,
                "timestamp_recovery": {
                    "reason": "segment_exceeds_duration",
                    "selected_method": "word_alignment",
                    "original_raw_text": " rejected native text",
                    "original_segments": [
                        {"start_seconds": 0, "end_seconds": 2.5, "text": " rejected native text"}
                    ],
                },
                "segments": [
                    {
                        "start_seconds": 0.0,
                        "end_seconds": 1.0,
                        "text": '<img src=x onerror="window.injected=1">',
                    }
                ],
            }
        )

    page.route("**/audio/transcribe", transcribe)
    enable_transcription_ui(page)
    assert uploaded == []  # Recording does not implicitly upload.
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    playwright.expect(page.locator("#transcript-info")).to_contain_text("时间戳越界后已重解码")
    assert b"\x1aE\xdf\xa3" in uploaded[0]
    assert page.locator("#transcript-output img").count() == 0
    with page.expect_download() as downloaded:
        page.locator("#transcript-download").click()
    exported = json.loads(Path(downloaded.value.path()).read_text())
    assert exported["corrected_text"] is None
    assert exported["raw_text"].startswith("<img")
    assert exported["timestamp_recovery"]["original_raw_text"] == " rejected native text"
    page.locator("#transcript-language").select_option("auto")
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    page.unroute("**/audio/transcribe", transcribe)
    page.route(
        "**/audio/transcribe", lambda route: route.fulfill(status=503, json={"detail": "missing"})
    )
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#asr-status")).to_contain_text("不可用")
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    assert page.locator("#audio-download").get_attribute("href").startswith("blob:")


def test_cancelled_transcription_ignores_late_result_and_preserves_audio(page):
    enable_transcription_ui(page)
    page.evaluate("""() => {
      const original = window.fetch.bind(window);
      window.fetch = (url, options) => String(url).endsWith('/audio/transcribe')
        ? new Promise(resolve => { window.releaseTranscript = () => resolve(new Response(
            JSON.stringify({raw_text: 'LATE', engine: 'fixture', model_name: 'fixture', language: 'en',
              duration_seconds: 1, inference_seconds: 1, segments: []}), {status: 200}
          )); }) : original(url, options);
    }""")
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcribe-cancel")).to_be_visible()
    page.locator("#transcribe-cancel").click()
    page.evaluate("window.releaseTranscript()")
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    playwright.expect(page.locator("#asr-status")).to_contain_text("已取消")
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    playwright.expect(page.locator("#record-clear")).to_be_enabled()
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#transcribe-button")).to_be_disabled()


def prepare_live_ui(page):
    def configuration(route):
        response = route.fetch()
        route.fulfill(json={**response.json(), "asr_available": True})

    page.route("**/ui/config", configuration)
    page.reload()
    playwright.expect(page.locator("#live-enabled")).to_be_enabled()
    page.locator("#live-enabled").check()
    page.clock.install()


def install_held_caption_requests(page):
    # A provider ignoring AbortSignal makes the ordering/cancellation checks adversarial.
    page.evaluate("""() => {
      const original = window.fetch.bind(window); window.captionRequests = [];
      window.fetch = async (url, options) => {
        if (!String(url).endsWith('/audio/transcribe')) return original(url, options);
        const file = options.body.get('file');
        const bytes = new Uint8Array(await file.arrayBuffer());
        return new Promise(resolve => {
          const request = {name: file.name, size: file.size, header: Array.from(bytes.slice(0, 44)),
            language: options.body.get('language'), course: options.body.get('course_id'),
            version: options.body.get('course_version'), resolve};
          window.captionRequests.push(request);
          document.querySelector('#live-info').dataset.requestCount = window.captionRequests.length;
        });
      };
      window.releaseCaption = (index, text, status = 200) => {
        window.captionRequests[index].resolve(new Response(JSON.stringify({engine: 'fixture',
          model_name: 'test-model', language: 'en', duration_seconds: 8, inference_seconds: 0.1,
          raw_text: text, corrected_text: null, segments: [{start_seconds: 0, end_seconds: 8, text}]
        }), {status}));
      };
    }""")


def test_live_actual_pcm_order_final_priority_history_and_course_binding(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.evaluate("""() => window.dispatchEvent(new CustomEvent('course-snapshot', {detail: {
      course_id: '00000000-0000-0000-0000-000000000003', course_version: 7,
      course_name: 'Live Accounting', content_fingerprint: 'c'.repeat(64),
    }}))""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("周期字幕已开启")
    playwright.expect(page.locator("#live-info")).to_have_attribute(
        "data-request-count", "1", timeout=20000
    )
    request = page.evaluate("window.captionRequests[0]")
    assert bytes(request["header"][0:4]) == b"RIFF"
    assert bytes(request["header"][8:12]) == b"WAVE"
    assert int.from_bytes(bytes(request["header"][24:28]), "little") == 16000
    assert int.from_bytes(bytes(request["header"][22:24]), "little") == 1
    assert request["size"] > 16000 * 2  # Actual AudioWorklet samples, not a fabricated WAV.
    assert request["language"] == "en" and request["version"] == "7"
    playwright.expect(page.locator("#transcript-language")).to_be_disabled()
    page.evaluate("window.dispatchEvent(new CustomEvent('course-snapshot', {detail: null}))")
    # Advancing timer while inference is held must skip snapshots rather than enqueue them.
    page.clock.fast_forward(24000)
    assert page.evaluate("window.captionRequests.length") == 1
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    playwright.expect(page.locator("#live-status")).to_contain_text("等待当前预览结束")
    playwright.expect(page.locator("#record-clear")).to_be_disabled()
    page.evaluate("window.releaseCaption(0, 'OBSOLETE preview')")
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "2")
    playwright.expect(page.locator("#live-text")).not_to_contain_text("OBSOLETE")
    assert page.evaluate("window.captionRequests[1].name.endsWith('.webm')")
    assert page.evaluate("window.captionRequests[1].version") == "7"
    page.evaluate("window.releaseCaption(1, '<img src=x onerror=alert(1)> FINAL')")
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    playwright.expect(page.locator("#transcript-text")).to_contain_text("FINAL")
    playwright.expect(page.locator("#record-clear")).to_be_enabled()
    assert page.locator("#transcript-output img").count() == 0
    with page.expect_download() as downloaded:
        page.locator("#live-download").click()
    history = json.loads(Path(downloaded.value.path()).read_text())
    assert [revision["kind"] for revision in history["revisions"]] == ["preview", "final"]
    assert history["revisions"][0]["result"]["raw_text"] == "OBSOLETE preview"
    assert history["course"]["course_version"] == 7
    assert history["revisions"][1]["result"]["corrected_text"] is None
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_live_preview_visible_and_cancel_rejects_late_results(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute(
        "data-request-count", "1", timeout=20000
    )
    page.evaluate("window.releaseCaption(0, '<img src=x> provisional')")
    playwright.expect(page.locator("#live-text")).to_contain_text("provisional")
    assert page.locator("#live-output img").count() == 0
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    page.clock.fast_forward(8000)
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "2")
    page.locator("#live-cancel").click()
    page.evaluate("window.releaseCaption(1, 'LATE cancelled')")
    playwright.expect(page.locator("#live-text")).not_to_contain_text("LATE")
    playwright.expect(page.locator("#live-status")).to_contain_text("不再自动上传")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    assert page.evaluate("window.captionRequests.length") == 2
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    with page.expect_download() as downloaded:
        page.locator("#live-download").click()
    history = json.loads(Path(downloaded.value.path()).read_text())
    assert history["cancelled"] is True and len(history["revisions"]) == 1
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#live-output")).to_be_hidden()


@pytest.mark.parametrize("failure", ["unavailable", "timeout"])
def test_live_preview_failure_preserves_recording_and_attempts_final(page, failure):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute(
        "data-request-count", "1", timeout=20000
    )
    if failure == "timeout":
        page.clock.fast_forward(240001)
        page.evaluate("window.releaseCaption(0, 'LATE timeout response')")
    else:
        page.evaluate("window.releaseCaption(0, 'failed', 503)")
    playwright.expect(page.locator("#live-status")).to_contain_text("预览已暂停")
    playwright.expect(page.locator("#record-stop")).to_be_enabled()
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "2")
    page.evaluate("window.releaseCaption(1, 'failed', 504)")
    playwright.expect(page.locator("#live-status")).to_contain_text("最终转录未完成")
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    playwright.expect(page.locator("#record-clear")).to_be_enabled()
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    assert page.locator("#audio-download").get_attribute("href").startswith("blob:")


def test_live_worklet_failure_falls_back_to_final_and_releases_context(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.evaluate("""() => {
      const Original = window.AudioContext;
      window.AudioContext = class extends Original {
        constructor(options) {super(options); window.captionContext = this;}
      };
      window.AudioWorkletNode = class {constructor() {throw new Error('unsupported');}};
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("无法启动字幕采集")
    assert page.evaluate("window.captionContext.state") == "closed"
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "1")
    assert page.evaluate("window.captionRequests[0].name.endsWith('.webm')")
    page.evaluate("window.releaseCaption(0, 'final after fallback')")
    playwright.expect(page.locator("#transcript-text")).to_contain_text("final after fallback")


@pytest.mark.parametrize("cancel_button", ["live-cancel", "transcribe-cancel"])
def test_cancel_automatic_final_cannot_become_completed_transcript(page, cancel_button):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.evaluate("""() => {
      window.AudioWorkletNode = class {constructor() {throw new Error('unavailable');}};
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("无法启动字幕采集")
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "1")
    page.locator(f"#{cancel_button}").click()
    page.evaluate("window.releaseCaption(0, 'LATE FINAL')")
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    playwright.expect(page.locator("#record-clear")).to_be_enabled()
    playwright.expect(page.locator("#live-download")).to_be_disabled()
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#record-start")).to_be_enabled()


def test_rolling_caption_range_gap_history_and_final_remain_separate(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    # Controlled PCM simulates long capture without accelerating the audio hardware clock.
    # MediaRecorder still creates the original real encoded browser recording.
    page.evaluate("""() => {
      const Original = window.AudioContext;
      window.AudioContext = class extends Original {
        createMediaStreamSource() {return {connect() {}, disconnect() {}};}
      };
      window.AudioWorkletNode = class {
        constructor() {this.port = {close() {}}; window.controlledPCM = this.port;}
        connect() {} disconnect() {}
      };
      window.feedPCM = seconds => {
        for (let i = 0; i < seconds; i++) window.controlledPCM.onmessage({data: new Int16Array(16000).buffer});
      };
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("周期字幕已开启")
    page.evaluate("window.feedPCM(32)")
    page.clock.fast_forward(8000)
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "1")
    assert page.evaluate("window.captionRequests[0].size") == 384044
    page.evaluate("window.releaseCaption(0, 'first raw window')")
    playwright.expect(page.locator("#live-info")).to_contain_text("20.0–32.0")
    playwright.expect(page.locator("#live-gap-note")).to_contain_text("缺口")
    page.evaluate("window.feedPCM(8)")
    page.clock.fast_forward(8000)
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "2")
    page.evaluate("window.feedPCM(40)")
    page.clock.fast_forward(40000)
    assert page.evaluate("window.captionRequests.length") == 2  # No busy snapshot queue.
    page.evaluate("window.releaseCaption(1, 'second raw window')")
    playwright.expect(page.locator("#live-info")).to_contain_text("28.0–40.0")
    page.clock.fast_forward(8000)
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "3")
    assert page.evaluate("window.captionRequests[2].size") == 384044
    page.evaluate("window.releaseCaption(2, 'third raw window')")
    playwright.expect(page.locator("#live-info")).to_contain_text("68.0–80.0")
    playwright.expect(page.locator("#live-text")).to_have_text("third raw window")
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "4")
    assert page.evaluate("window.captionRequests[3].name.endsWith('.webm')")
    page.evaluate("window.releaseCaption(3, 'complete original recording')")
    playwright.expect(page.locator("#transcript-text")).to_have_text("complete original recording")
    with page.expect_download() as downloaded:
        page.locator("#live-download").click()
    history = json.loads(Path(downloaded.value.path()).read_text())
    assert history["schema_version"] == "2" and history["mode"] == "periodic-windowed"
    assert history["preview_timebase"] == "captured-pcm"
    assert history["revisions"][0]["window"] == {"start_seconds": 20, "end_seconds": 32}
    assert history["revisions"][1]["gap_before"] is None
    assert history["revisions"][2]["gap_before"] == {"start_seconds": 40, "end_seconds": 68}
    assert history["revisions"][3]["window"] is None
    assert [r["result"]["raw_text"] for r in history["revisions"]] == [
        "first raw window", "second raw window", "third raw window", "complete original recording"
    ]


def test_suspended_caption_audio_stops_preview_without_losing_recording(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.evaluate("""() => {
      const Original = window.AudioContext;
      window.AudioContext = class extends Original {
        constructor(options) {super(options); window.captionContext = this;}
      };
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("周期字幕已开启")
    page.evaluate("window.captionContext.suspend()")
    playwright.expect(page.locator("#live-status")).to_contain_text("采集已中断")
    assert page.evaluate("window.captionContext.state") == "closed"
    playwright.expect(page.locator("#record-stop")).to_be_enabled()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "1")
    assert page.evaluate("window.captionRequests[0].name.endsWith('.webm')")
    page.evaluate("window.releaseCaption(0, 'final after interruption')")
    playwright.expect(page.locator("#transcript-text")).to_have_text("final after interruption")


def prepare_translation_ui(page, text=" Asset cost. "):
    def config(route):
        route.fulfill(
            json={**route.fetch().json(), "asr_available": True, "translation_available": True}
        )

    page.route("**/ui/config", config)
    page.reload()
    # Complete through the actual recorder render path, using a deterministic ASR response.
    page.route(
        "**/audio/transcribe",
        lambda route: route.fulfill(
            json={
                "engine": "fixture",
                "model_name": "fixture",
                "language": "en",
                "duration_seconds": 1,
                "inference_seconds": 0.1,
                "source": {"sha256": "a" * 64},
                "course": {"course_version": 3},
                "raw_text": text,
                "corrected_text": None,
                "segments": [{"start_seconds": 0, "end_seconds": 1, "text": text}],
            }
        ),
    )
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#translate-button")).to_be_enabled()


def translation_response(text=" Asset cost. "):
    import hashlib

    translated = '<img src=x onerror="window.injected=1">资产成本。'
    return {
        "source_text": text,
        "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "source_language": "en",
        "target_language": "zh-Hans",
        "translated_text": translated,
        "chunks": [{"source_text": text, "translated_text": translated}],
        "engine": "fixture",
        "model_name": "fixture",
    }


def test_translation_manual_safe_render_export_failure_retry_and_invalidation(page):
    requests = []

    def translate(route):
        requests.append(route.request.post_data_json)
        route.fulfill(json=translation_response())

    page.route("**/translation/translate", translate)
    prepare_translation_ui(page)
    assert requests == []
    page.locator("#translate-button").click()
    playwright.expect(page.locator("#translation-output")).to_be_visible()
    assert requests == [
        {"text": " Asset cost. ", "source_language": "en", "target_language": "zh-Hans"}
    ]
    assert page.locator("#transcript-text").inner_text() == " Asset cost. "
    assert page.locator("#translation-output img").count() == 0
    assert page.evaluate("window.injected") is None
    with page.expect_download() as downloaded:
        page.locator("#translation-download").click()
    exported = json.loads(Path(downloaded.value.path()).read_text())
    assert exported["source_transcript"]["source"]["sha256"] == "a" * 64
    assert exported["source_transcript"]["course"]["course_version"] == 3
    assert exported["source_transcript"]["corrected_text"] is None
    assert exported["translation"]["source_text"] == exported["source_transcript"]["raw_text"]
    page.unroute("**/translation/translate", translate)
    page.route(
        "**/translation/translate", lambda r: r.fulfill(status=504, json={"detail": "timeout"})
    )
    page.locator("#translate-button").click()
    playwright.expect(page.locator("#translation-status")).to_contain_text("超时")
    playwright.expect(page.locator("#translation-output")).to_be_hidden()
    playwright.expect(page.locator("#translate-button")).to_be_enabled()
    assert page.locator("#transcript-text").inner_text() == " Asset cost. "
    page.unroute("**/translation/translate")
    page.route("**/translation/translate", lambda r: r.fulfill(json=translation_response("wrong")))
    page.locator("#translate-button").click()
    playwright.expect(page.locator("#translation-status")).to_contain_text("校验失败")
    page.locator("#transcript-language").select_option("zh")
    playwright.expect(page.locator("#translation-output")).to_be_hidden()
    playwright.expect(page.locator("#translate-button")).to_be_disabled()


@pytest.mark.parametrize("action", ["cancel", "clear", "language"])
def test_translation_ignores_late_response_after_invalidating_action(page, action):
    prepare_translation_ui(page)
    page.evaluate(
        """data => {
      const original = window.fetch.bind(window);
      window.fetch = (url, options) => String(url).endsWith('/translation/translate')
        ? new Promise(resolve => { window.releaseTranslation = () => resolve(new Response(
          JSON.stringify(data), {status: 200})); }) : original(url, options);
    }""",
        translation_response(),
    )
    page.locator("#translate-button").click()
    playwright.expect(page.locator("#translate-cancel")).to_be_visible()
    if action == "cancel":
        page.locator("#translate-cancel").click()
        assert page.locator("#transcript-text").inner_text() == " Asset cost. "
    elif action == "clear":
        page.locator("#record-clear").click()
    else:
        page.locator("#transcript-language").select_option("auto")
    page.evaluate("window.releaseTranslation()")
    page.wait_for_timeout(100)
    playwright.expect(page.locator("#translation-output")).to_be_hidden()
    assert page.locator("#translation-text").inner_text() == ""


def test_translation_long_text_wraps_on_mobile(page):
    prepare_translation_ui(page)
    data = translation_response()
    data["translated_text"] = "资产成本。" * 100 + "unbroken" * 100
    data["chunks"][0]["translated_text"] = data["translated_text"]
    page.route("**/translation/translate", lambda route: route.fulfill(json=data))
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#translate-button").click()
    playwright.expect(page.locator("#translation-output")).to_be_visible()
    assert page.locator("#translation-text").inner_text() == data["translated_text"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def prepare_bilingual_ui(page, enabled=True):
    def configuration(route):
        route.fulfill(json={**route.fetch().json(), "asr_available": True,
                            "translation_available": True})
    page.route("**/ui/config", configuration)
    page.reload()
    playwright.expect(page.locator("#live-enabled")).to_be_enabled()
    playwright.expect(page.locator("#live-translation-enabled")).to_be_disabled()
    page.locator("#live-enabled").check()
    playwright.expect(page.locator("#live-translation-enabled")).to_be_enabled()
    if enabled:
        page.locator("#live-translation-enabled").check()
    page.clock.install()
    install_held_caption_requests(page)
    page.evaluate("""() => {
      const Original = window.AudioContext;
      window.AudioContext = class extends Original {
        createMediaStreamSource() {return {connect() {}, disconnect() {}};}
      };
      window.AudioWorkletNode = class {
        constructor() {this.port = {close() {}}; window.controlledPCM = this.port;}
        connect() {} disconnect() {}
      };
      window.feedPCM = seconds => {
        for (let i = 0; i < seconds; i++) window.controlledPCM.onmessage({data: new Int16Array(16000).buffer});
      };
      const originalFetch = window.fetch.bind(window); window.translationRequests = [];
      window.fetch = (url, options) => String(url).endsWith('/translation/translate')
        ? new Promise(resolve => {
          window.translationRequests.push({text: JSON.parse(options.body).text, resolve});
          document.querySelector('#live-translation-status').dataset.requests = window.translationRequests.length;
        }) : originalFetch(url, options);
      window.releaseTranslation = (index, data, status = 200) => window.translationRequests[index].resolve(
        new Response(JSON.stringify(data), {status}));
    }""")
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("周期字幕已开启")
    playwright.expect(page.locator("#live-translation-enabled")).to_be_disabled()


def bilingual_preview(page, text):
    previous = page.evaluate("window.captionRequests.length")
    page.evaluate("window.feedPCM(8)")
    page.clock.fast_forward(8000)
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", str(previous + 1))
    page.evaluate("([index, text]) => window.releaseCaption(index, text)", [previous, text])
    playwright.expect(page.locator("#live-text")).to_have_text(text)


def finish_bilingual_asr(page, text="COMPLETE RAW"):
    previous = page.evaluate("window.captionRequests.length")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", str(previous + 1))
    page.evaluate("([index, text]) => window.releaseCaption(index, text)", [previous, text])
    playwright.expect(page.locator("#transcript-text")).to_have_text(text)


def test_auto_translation_opt_in_is_required(page):
    prepare_bilingual_ui(page, enabled=False)
    bilingual_preview(page, "English only")
    finish_bilingual_asr(page)
    assert page.evaluate("window.translationRequests.length") == 0
    playwright.expect(page.locator("#live-translation-panel")).to_be_hidden()
    playwright.expect(page.locator("#translate-button")).to_be_enabled()


def test_bilingual_latest_queue_final_priority_history_export_and_mobile(page):
    prepare_bilingual_ui(page)
    for text in ["raw one", "raw two", "raw three"]:
        bilingual_preview(page, text)
    assert page.evaluate("window.translationRequests.length") == 1
    page.evaluate("data => window.releaseTranslation(0, data)", translation_response("raw one"))
    playwright.expect(page.locator("#live-translation-status")).to_have_attribute("data-requests", "2")
    assert page.evaluate("window.translationRequests[1].text") == "raw three"
    playwright.expect(page.locator("#live-translation-source")).to_have_text("raw one")
    page.evaluate("data => window.releaseTranslation(1, data)", translation_response("raw three"))
    playwright.expect(page.locator("#live-translation-output")).to_be_visible()
    assert page.locator("#live-translation-source").text_content() == "raw three"
    assert page.locator("#live-translation-panel img").count() == 0
    for text in ["raw four", "raw five"]:
        bilingual_preview(page, text)
    playwright.expect(page.locator("#live-translation-source")).to_have_text("raw three")
    finish_bilingual_asr(page)
    playwright.expect(page.locator("#translate-button")).to_be_disabled()
    page.evaluate("data => window.releaseTranslation(2, data)", translation_response("raw four"))
    playwright.expect(page.locator("#live-translation-status")).to_have_attribute("data-requests", "4")
    assert page.evaluate("window.translationRequests[3].text") == "COMPLETE RAW"
    assert page.locator("#live-translation-text").inner_text() == ""
    final = translation_response("COMPLETE RAW")
    final["translated_text"] = "完整译文" * 100 + "unbroken" * 100
    final["chunks"][0]["translated_text"] = final["translated_text"]
    page.evaluate("data => window.releaseTranslation(3, data)", final)
    playwright.expect(page.locator("#live-translation-info")).to_have_text("完整录音 · 中文译文")
    playwright.expect(page.locator("#session-capture-info")).to_contain_text("含中文译文")
    playwright.expect(page.locator("#live-translation-cancel")).to_be_hidden()
    playwright.expect(page.locator("#translate-button")).to_be_enabled()
    with page.expect_download() as downloaded:
        page.locator("#live-translation-download").click()
    bundle = json.loads(Path(downloaded.value.path()).read_text())
    assert bundle["caption_history"]["schema_version"] == "2"
    revisions = bundle["caption_history"]["revisions"]
    entries = bundle["translation_history"]["entries"]
    assert len(revisions) == len(entries) == 6
    assert [entry["status"] for entry in entries] == [
        "succeeded", "skipped", "succeeded", "succeeded", "skipped", "succeeded"
    ]
    assert entries[1]["reason"] == "superseded" and entries[4]["reason"] == "recording-ended"
    for entry in entries:
        revision = revisions[entry["source_revision_sequence"] - 1]
        assert revision["result"]["corrected_text"] is None
        if entry["translation"]:
            assert entry["translation"]["source_text"] == revision["result"]["raw_text"]
    assert revisions[-1]["kind"] == "final" and revisions[-1]["window"] is None
    assert entries[-1]["translation"]["translated_text"] == final["translated_text"]
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_auto_translation_failure_pauses_while_english_continues_and_manual_retry_works(page):
    prepare_bilingual_ui(page)
    bilingual_preview(page, "first raw")
    page.evaluate("window.releaseTranslation(0, {}, 503)")
    playwright.expect(page.locator("#live-translation-status")).to_contain_text("自动翻译已暂停")
    bilingual_preview(page, "second raw")
    finish_bilingual_asr(page)
    assert page.evaluate("window.translationRequests.length") == 1
    playwright.expect(page.locator("#translate-button")).to_be_enabled()
    page.locator("#translate-button").click()
    page.wait_for_function("() => window.translationRequests.length === 2")
    page.evaluate("data => window.releaseTranslation(1, data)", translation_response("COMPLETE RAW"))
    playwright.expect(page.locator("#translation-output")).to_be_visible()
    assert page.locator("#transcript-text").inner_text() == "COMPLETE RAW"
    assert page.locator("#live-text").inner_text() == "second raw"


@pytest.mark.parametrize("button", ["live-translation-cancel", "live-cancel"])
def test_cancel_bilingual_late_response_cannot_touch_next_recording(page, button):
    prepare_bilingual_ui(page)
    bilingual_preview(page, "OLD recording")
    page.locator(f"#{button}").click()
    if button == "live-translation-cancel":
        finish_bilingual_asr(page)
    else:
        page.locator("#record-stop").click()
        playwright.expect(page.locator("#record-clear")).to_be_enabled()
    page.locator("#record-clear").click()
    page.locator("#record-start").click()
    playwright.expect(page.locator("#live-status")).to_contain_text("周期字幕已开启")
    bilingual_preview(page, "NEW recording")
    page.wait_for_function("() => window.translationRequests.length === 2")
    page.evaluate("data => window.releaseTranslation(0, data)", translation_response("OLD recording"))
    page.wait_for_timeout(100)
    playwright.expect(page.locator("#live-translation-cancel")).to_be_visible()
    # The new recording has no completed translation yet. The old response
    # must not populate its output ("raw one" belongs to a different test).
    playwright.expect(page.locator("#live-translation-source")).to_have_text("")
    playwright.expect(page.locator("#live-translation-output")).to_be_hidden()
    page.evaluate("data => window.releaseTranslation(1, data)", translation_response("NEW recording"))
    playwright.expect(page.locator("#live-translation-output")).to_be_visible()
    assert page.locator("#live-translation-source").text_content() == "NEW recording"
    with page.expect_download() as downloaded:
        page.locator("#live-translation-download").click()
    bundle = json.loads(Path(downloaded.value.path()).read_text())
    assert len(bundle["translation_history"]["entries"]) == 1
    assert bundle["translation_history"]["entries"][0]["translation"]["source_text"] == "NEW recording"


def test_final_asr_failure_cancels_auto_translation_and_preserves_audio(page):
    prepare_bilingual_ui(page)
    bilingual_preview(page, "PREVIEW")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#live-info")).to_have_attribute("data-request-count", "2")
    page.evaluate("window.releaseCaption(1, 'failed', 503)")
    playwright.expect(page.locator("#live-translation-status")).to_contain_text("完整录音转录未完成")
    page.evaluate("data => window.releaseTranslation(0, data)", translation_response("PREVIEW"))
    playwright.expect(page.locator("#live-translation-output")).to_be_hidden()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    assert page.locator("#audio-download").get_attribute("href").startswith("blob:")


def test_manual_numeric_review_visible_preserves_text_and_export(page):
    from lecture_copilot.translation.quality import review_numbers
    text = 'Annual expense is $2,000.'
    data = translation_response(text)
    data['numeric_review'] = review_numbers(text, data['translated_text']).model_dump()
    page.route('**/translation/translate', lambda r: r.fulfill(json=data))
    prepare_translation_ui(page, text)
    page.locator('#translate-button').click()
    playwright.expect(page.locator('#translation-quality')).to_contain_text('2000')
    playwright.expect(page.locator('#translation-quality')).to_contain_text('请核查数字')
    assert page.locator('#transcript-text').inner_text() == text
    assert page.locator('#translation-text').inner_text() == data['translated_text']
    with page.expect_download() as downloaded:
        page.locator('#translation-download').click()
    bundle = json.loads(Path(downloaded.value.path()).read_text())
    assert bundle['translation']['numeric_review']['unmatched_source_numbers'] == ['2000']
    assert bundle['source_transcript']['raw_text'] == text


def test_automatic_numeric_review_visible_and_retained_in_history(page):
    from lecture_copilot.translation.quality import review_numbers
    text = 'Annual expense is $2,000.'
    prepare_bilingual_ui(page)
    bilingual_preview(page, text)
    data = translation_response(text)
    data['numeric_review'] = review_numbers(text, data['translated_text']).model_dump()
    page.evaluate('data => window.releaseTranslation(0, data)', data)
    playwright.expect(page.locator('#live-translation-quality')).to_contain_text('2000')
    assert page.locator('#live-text').inner_text() == text
    with page.expect_download() as downloaded:
        page.locator('#live-translation-download').click()
    bundle = json.loads(Path(downloaded.value.path()).read_text())
    review = bundle['translation_history']['entries'][0]['translation']['numeric_review']
    assert review['requires_review'] and review['unmatched_source_numbers'] == ['2000']



def test_course_asr_hints_opt_in_same_audio_retry_export_and_language_guard(page):
    requests = []
    binding = {"course_id": "00000000-0000-0000-0000-000000000003", "course_version": 7,
               "course_name": "Accounting", "content_fingerprint": "a" * 64}
    import hashlib
    hints = {"policy": "confirmed-labels-v1", "course": binding,
             "phrases": [{"text": "Depreciation", "category": "glossary", "item_index": 0}],
             "prompt_sha256": hashlib.sha256(b"Depreciation").hexdigest(), "omitted_count": 0}
    def transcribe(route):
        requests.append(route.request.post_data_buffer)
        route.fulfill(json={"engine": "fixture", "model_name": "test", "language": "en",
            "duration_seconds": 1., "inference_seconds": .1, "raw_text": " Raw speech.",
            "corrected_text": None, "course": binding, "segments": [],
            "decoding_hints": hints if b'name="use_course_hints"' in requests[-1] else None})
    page.route("**/audio/transcribe", transcribe)
    enable_transcription_ui(page)
    playwright.expect(page.locator("#asr-course-hints")).to_be_disabled()
    # The recording's course snapshot is captured at start, independent of later workspace edits.
    page.locator("#record-clear").click()
    page.evaluate("binding => window.dispatchEvent(new CustomEvent('course-snapshot', {detail: binding}))", binding)
    playwright.expect(page.locator("#asr-course-hints")).to_be_enabled()
    assert not page.locator("#asr-course-hints").is_checked()
    page.locator("#record-start").click()
    playwright.expect(page.locator("#asr-course-hints")).to_be_disabled()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    assert b'name="use_course_hints"' not in requests[-1]
    playwright.expect(page.locator("#asr-hints-download")).to_be_hidden()
    page.locator("#asr-course-hints").check()
    playwright.expect(page.locator("#transcript-output")).to_be_hidden()
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcript-info")).to_contain_text("1 个已确认术语")
    assert b'name="use_course_hints"' in requests[-1]
    with page.expect_download() as download:
        page.locator("#asr-hints-download").click()
    assert json.loads(Path(download.value.path()).read_text()) == hints
    with page.expect_download() as download:
        page.locator("#transcript-download").click()
    assert json.loads(Path(download.value.path()).read_text())["decoding_hints"] == hints
    page.locator("#transcript-language").select_option("auto")
    playwright.expect(page.locator("#asr-course-hints")).to_be_disabled()
    assert not page.locator("#asr-course-hints").is_checked()
    playwright.expect(page.locator("#audio-output")).to_be_visible()
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    assert b'name="use_course_hints"' not in requests[-1]


def test_setup_presence_report_is_explicit_safe_and_mobile(page):
    requests = []
    page.on('request', lambda request: requests.append(request.url) if request.url.endswith('/ui/setup') else None)
    page.reload()
    assert requests == []
    page.locator('#setup-refresh').click()
    playwright.expect(page.locator('#setup-results details')).to_have_count(4)
    playwright.expect(page.locator('#setup-status')).to_contain_text('未加载模型')
    page.locator('#setup-results summary').nth(1).click()
    playwright.expect(page.locator('#setup-results')).to_contain_text('LECTURE_COPILOT_ASR_MODEL_PATH')
    assert len(requests) == 1
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    response = page.request.get(page.url.rstrip('/') + '/ui/setup')
    assert response.headers['cache-control'] == 'no-store'
    assert response.json()['server_contacted'] is False


def test_setup_rejects_invalid_report_and_renders_text_without_html(page):
    real = page.request.get(page.url.rstrip('/') + '/ui/setup').json()
    pattern = '**/ui/setup'
    invalid = {**real, 'inference_tested': True}
    page.route(pattern, lambda route: route.fulfill(json=invalid))
    page.locator('#setup-refresh').click()
    playwright.expect(page.locator('#setup-status')).to_contain_text('回执无效')
    playwright.expect(page.locator('#setup-results details')).to_have_count(0)
    page.unroute(pattern)
    real['components'][0]['actions'] = ['<img src=x onerror="window.setupInjected=1">']
    page.route(pattern, lambda route: route.fulfill(json=real))
    page.locator('#setup-refresh').click()
    playwright.expect(page.locator('#setup-results details')).to_have_count(4)
    page.locator('#setup-results summary').first.click()
    playwright.expect(page.locator('#setup-results')).to_contain_text('<img')
    assert page.evaluate('window.setupInjected') is None
    page.unroute(pattern)


def test_caption_recovery_keeps_recording_and_exports_failed_window_before_any_success(page):
    prepare_live_ui(page)
    install_held_caption_requests(page)
    page.evaluate("""() => {
      const Original = window.AudioContext;
      window.AudioContext = class extends Original {
        createMediaStreamSource() {return {connect() {}, disconnect() {}};}
      };
      window.AudioWorkletNode = class {
        constructor() {this.port = {close() {}}; window.controlledPCM = this.port;}
        connect() {} disconnect() {}
      };
      window.feedPCM = seconds => {
        for (let i = 0; i < seconds; i++) window.controlledPCM.onmessage({data: new Int16Array(16000).buffer});
      };
    }""")
    page.locator('#record-start').click()
    playwright.expect(page.locator('#live-status')).to_contain_text('周期字幕已开启')
    page.evaluate('window.feedPCM(4)')
    page.clock.fast_forward(4000)
    playwright.expect(page.locator('#live-info')).to_have_attribute('data-request-count', '1')
    page.evaluate("window.releaseCaption(0, 'failed', 502)")
    playwright.expect(page.locator('#live-status')).to_contain_text('连续恢复 1/2')
    playwright.expect(page.locator('#record-stop')).to_be_enabled()
    playwright.expect(page.locator('#live-download')).to_be_enabled()
    with page.expect_download() as downloaded:
        page.locator('#live-download').click()
    history = json.loads(Path(downloaded.value.path()).read_text())
    assert not history['revisions']
    assert history['failures'][0]['http_status'] == 502
    assert history['failures'][0]['window'] == {'start_seconds': 0, 'end_seconds': 4}
    assert history['failures'][0]['recovery'] == 'next-fresh-window'
    page.evaluate('window.feedPCM(4)')
    page.clock.fast_forward(4000)
    playwright.expect(page.locator('#live-info')).to_have_attribute('data-request-count', '2')
    page.evaluate("window.releaseCaption(1, 'recovered original raw')")
    playwright.expect(page.locator('#live-text')).to_have_text('recovered original raw')
    playwright.expect(page.locator('#live-info')).to_contain_text('0.0–8.0')
    page.locator('#record-stop').click()
    playwright.expect(page.locator('#live-info')).to_have_attribute('data-request-count', '3')
    page.evaluate("window.releaseCaption(2, 'complete original raw')")
    playwright.expect(page.locator('#transcript-text')).to_have_text('complete original raw')


def test_workspace_navigation_default_and_preserved_form(page, server):
    separate = page.context.new_page()
    try:
        separate.goto(server)
        playwright.expect(separate.locator('#view-classroom')).to_be_visible()
        playwright.expect(separate.locator('#view-materials')).to_be_hidden()
        playwright.expect(separate.locator('.workspace-secondary')).not_to_have_attribute('open', '')
        separate.locator('#classroom-title').fill('Keep this classroom')
        separate.locator('[data-workspace-target="materials"]').click()
        playwright.expect(separate.locator('#view-classroom')).to_be_hidden()
        playwright.expect(separate.locator('#view-materials')).to_be_visible()
        separate.locator('[data-workspace-target="classroom"]').click()
        playwright.expect(separate.locator('#classroom-title')).to_have_value('Keep this classroom')
        separate.locator('[data-workspace-target="all"]').click()
        playwright.expect(separate.locator('.workspace-secondary')).to_have_attribute('open', '')
        separate.set_viewport_size({'width': 390, 'height': 844})
        assert separate.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        separate.close()

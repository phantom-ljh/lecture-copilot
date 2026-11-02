"""Real persistence/UI/queue checks with an explicitly synthetic server ASR provider."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    pytest.skip("Enable RUN_BROWSER_TESTS=1 for browser tests", allow_module_level=True)

from test_capture import wav
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

page = browser_page


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0)); port = connection.getsockname()[1]
    address = f"http://127.0.0.1:{port}"
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "browser_asr_server:app", "--app-dir", "tests",
                                "--host", "127.0.0.1", "--port", str(port)], env={**os.environ,
                                "LECTURE_COPILOT_SESSION_DATABASE_PATH": str(tmp_path_factory.mktemp("chunk-text") / "sessions.sqlite3"),
                                "LECTURE_COPILOT_COURSE_DATABASE_PATH": str(tmp_path_factory.mktemp("chunk-course") / "courses.sqlite3")},
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                with urlopen(address + "/ui/config", timeout=1):
                    break
            except OSError:
                if process.poll() is not None:
                    pytest.fail("synthetic browser ASR host exited")
                time.sleep(0.1)
        else:
            pytest.fail("synthetic browser ASR host did not start")
        yield address
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()


def prepare(page, count=3, state="completed", title="Transcript classroom", silence=False, translation=False):
    def configured(route):
        response = route.fetch(); config = response.json(); config["asr_available"] = True; config["translation_available"] = translation
        route.fulfill(response=response, json=config)
    page.route("**/ui/config", configured)
    page.reload()
    identifier = str(uuid4()); base = page.url.rstrip("/") + "/api/v1/captures"
    assert page.request.post(base, data={"capture_id": identifier, "title": title}).ok
    for sequence in range(count):
        assert page.request.put(f"{base}/{identifier}/chunks/{sequence}", data=wav(480000, value=0 if silence else 123), headers={"Content-Type": "audio/wav"}).ok
    if state != "open":
        assert page.request.post(f"{base}/{identifier}/close", data={"expected_chunks": count, "state": state}).ok
    reopen(page, identifier, title)
    return identifier


def reopen(page, identifier, title="Transcript classroom"):
    page.locator("#classroom-refresh").click()
    page.wait_for_function("id => !!document.querySelector(`#classroom-saved option[value='${id}']`)", arg=identifier)
    page.locator("#classroom-saved").select_option(identifier); page.locator("#classroom-open").click()
    playwright.expect(page.locator("#classroom-summary")).to_contain_text(title)
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("段文字")


def calls(page, identifier):
    return [item for item in page.request.get(page.url.rstrip("/") + "/test-asr-calls").json() if identifier in item["filename"]]


def generate(page, count):
    playwright.expect(page.locator("#classroom-transcribe")).to_be_enabled()
    page.locator("#classroom-transcribe").click()
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text(f"已有 {count} / {count}", timeout=15000)
    playwright.expect(page.locator("#classroom-transcript-refresh")).to_be_enabled()


def test_explicit_course_binding_survives_edit_refresh_and_partial_queue_resume(page):
    from test_courses import pack

    base = page.url.rstrip("/")
    # Reuse the actual context builder, then open the saved course through its UI.
    class ContextClient:
        def post(self, path, json):
            return page.request.post(base + path, data=json)

    identifier = prepare(page)
    original = pack(ContextClient())
    course_id = original["course_id"]
    assert page.request.post(base + "/api/v1/courses", data=original).ok
    review_url = f"{base}/api/v1/courses/{course_id}/reviews"
    review = {"expected_version": 1, "category": "glossary", "item_index": 0,
              "label": "Depreciation", "value": "Reviewed definition"}
    assert page.request.patch(review_url, data=review).ok
    page.locator("#refresh-courses").click()
    page.wait_for_function("id => !!document.querySelector(`#saved-courses option[value='${id}']`)", arg=course_id)
    page.locator("#saved-courses").select_option(course_id)
    page.locator("#load-button").click()
    # Course terms now require an explicit, scoped selection before binding.
    page.locator('#classroom-options').evaluate('element => { element.open = true; }')
    page.locator('#course-hint-options input[type=checkbox]').first.check()
    playwright.expect(page.locator("#classroom-bind-hints")).to_be_enabled()
    page.locator("#classroom-bind-hints").click()
    playwright.expect(page.locator("#classroom-hints-info")).to_contain_text("版本 2")
    playwright.expect(page.locator("#classroom-bind-hints")).to_be_disabled()
    recipe = page.request.get(f"{base}/api/v1/captures/{identifier}").json()["decoding_hints"]
    assert recipe["phrases"][0]["text"] == "Depreciation"

    # Editing the course cannot alter the already bound class, even on resume.
    assert page.request.patch(review_url, data={**review, "expected_version": 2, "label": "Asset cost"}).ok
    page.route(f"**/captures/{identifier}/chunks/1/transcript", lambda route: route.fulfill(status=502, json={"detail": "fixture failure"})
               if route.request.method == "POST" else route.continue_())
    page.locator("#classroom-transcribe").click()
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("处理已停止")
    assert len(calls(page, identifier)) == 1
    page.unroute(f"**/captures/{identifier}/chunks/1/transcript")
    page.reload(); reopen(page, identifier); generate(page, 3)
    assert len(calls(page, identifier)) == 3
    assert all(item["decoding_hints"] == recipe for item in calls(page, identifier))
    playwright.expect(page.locator("#classroom-hints-info")).to_contain_text("版本 2")
    page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-info")).to_contain_text("固定课程术语（版本 2）")
    with page.expect_download() as download:
        page.locator("#classroom-export-json").click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload["capture"]["decoding_hints"] == recipe
    assert all(item["result"]["decoding_hints"] == recipe for item in payload["transcripts"])


def test_serial_queue_persists_refreshes_without_redecode_and_preserves_raw_json(page):
    identifier = prepare(page)
    generate(page, 3)
    playwright.expect(page.locator("#classroom-hints-info")).to_contain_text("已固定为不使用课件术语")
    assert [item["filename"].split("-")[-1] for item in calls(page, identifier)] == ["000.wav", "001.wav", "002.wav"]
    page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-text")).to_contain_text("<script>window.injected=1</script>")
    assert page.evaluate("window.injected") is None
    with page.expect_download() as download:
        page.locator("#classroom-transcript-download").click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload["transcript"]["result"]["raw_text"].startswith(" original ")
    assert payload["transcript"]["result"]["engine"] == "synthetic-browser-test"
    page.reload(); reopen(page, identifier); generate(page, 3)
    assert len(calls(page, identifier)) == 3
    page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-info")).to_contain_text("原始识别")


def test_global_sample_timeline_and_bounded_segment_pages_seek_correct_audio(page):
    prepare(page, count=2); generate(page, 2)
    page.locator("#classroom-text-chunk").select_option("1"); page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-text-segments .transcript-segment")).to_have_count(50)
    playwright.expect(page.locator("#classroom-text-segments button").first).to_contain_text("课堂 30.00")
    page.locator("#classroom-segments-next").click()
    playwright.expect(page.locator("#classroom-segments-info")).to_contain_text("第 2 页")
    page.locator("#classroom-text-segments button").first.click()
    playwright.expect(page.locator("#classroom-audio-output")).to_be_visible()
    page.wait_for_function("() => document.getElementById('classroom-player').currentTime > 14")
    page.locator("#classroom-segments-next").click()
    playwright.expect(page.locator("#classroom-text-segments .transcript-segment")).to_have_count(1)
    page.locator("#classroom-text-prev").click()
    playwright.expect(page.locator("#classroom-raw-info")).to_contain_text("第 1 段")


def test_failure_stops_later_work_then_refresh_and_retry_skip_committed_prefix(page):
    identifier = prepare(page)
    page.route(f"**/captures/{identifier}/chunks/1/transcript", lambda route: route.fulfill(status=502, json={"detail": "fixture failure"})
               if route.request.method == "POST" else route.continue_())
    page.locator("#classroom-transcribe").click()
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("处理已停止")
    assert len(calls(page, identifier)) == 1
    page.unroute(f"**/captures/{identifier}/chunks/1/transcript")
    page.reload(); reopen(page, identifier); generate(page, 3)
    assert len(calls(page, identifier)) == 3


def test_cancelled_late_reply_preserves_current_server_result_but_stops_next_chunk(page):
    identifier = prepare(page)
    page.evaluate("""() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).includes('/chunks/0/transcript')) {
          window.replyReady = true; await new Promise(resolve => { window.releaseReply = resolve; });
        }
        return response;
      };
    }""")
    page.locator("#classroom-transcribe").click()
    page.wait_for_function("() => window.replyReady === true")
    playwright.expect(page.locator("#classroom-delete")).to_be_disabled()
    page.locator("#classroom-transcribe-cancel").click()
    page.evaluate("() => { window.releaseReply(); }")
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("已停止等待")
    assert len(calls(page, identifier)) == 1
    page.locator("#classroom-transcript-refresh").click()
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("已有 1 / 3")
    generate(page, 3); assert len(calls(page, identifier)) == 3


def test_language_results_are_separate_and_interrupted_capture_remains_interrupted(page):
    identifier = prepare(page, count=1, state="interrupted")
    generate(page, 1)
    page.locator("#classroom-language").select_option("zh")
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("已有 0 / 1")
    generate(page, 1); page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-text")).to_contain_text("原始中文")
    assert [item["language"] for item in calls(page, identifier)] == ["en", "zh"]
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("录制中断")
    page.locator("#classroom-language").select_option("en")
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("已有 1 / 1")


def test_open_recording_requires_explicit_interrupted_close_before_transcription(page):
    identifier = prepare(page, count=1, state="open")
    playwright.expect(page.locator("#classroom-transcribe")).to_be_disabled()
    page.locator("#classroom-close").click()
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("录制中断")
    generate(page, 1); assert len(calls(page, identifier)) == 1


def test_corrupt_receipt_is_not_displayed_and_committed_result_recovers(page):
    identifier = prepare(page, count=1)
    def corrupt(route):
        response = route.fetch(); value = response.json(); value["result"]["raw_text"] = "invented text"
        route.fulfill(response=response, json=value)
    page.route(f"**/captures/{identifier}/chunks/0/transcript", corrupt)
    page.locator("#classroom-transcribe").click()
    playwright.expect(page.locator("#classroom-text-status")).to_contain_text("处理已停止")
    playwright.expect(page.locator("#classroom-transcript-output")).to_be_hidden()
    page.unroute(f"**/captures/{identifier}/chunks/0/transcript")
    page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-text")).to_contain_text("original")


def test_delete_cascades_text_and_mobile_content_does_not_overflow(page):
    identifier = prepare(page, count=1, title="A" * 120)
    generate(page, 1); page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-text")).to_be_visible()
    page.set_viewport_size({"width": 360, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.on("dialog", lambda dialog: dialog.accept()); page.locator("#classroom-delete").click()
    playwright.expect(page.locator("#classroom-transcription-panel")).to_be_hidden()
    assert page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0/transcript").status == 404


def test_empty_recognition_is_saved_and_displayed_without_retry_loop(page):
    identifier = prepare(page, count=1, silence=True)
    generate(page, 1); page.locator("#classroom-text-open").click()
    playwright.expect(page.locator("#classroom-raw-text")).to_contain_text("未检测到语音文字")
    playwright.expect(page.locator("#classroom-text-segments .transcript-segment")).to_have_count(0)
    generate(page, 1); assert len(calls(page, identifier)) == 1


def test_whole_class_exports_preserve_missing_empty_and_raw_source_without_asr(page):
    identifier = prepare(page, count=3, state='interrupted')
    base = page.url.rstrip('/') + f'/api/v1/captures/{identifier}'
    first = page.request.post(base + '/chunks/0/transcript', data={'language': 'en'}).json()
    # Save empty speech in a second capture below; here missing chunks stay explicit.
    before = len(calls(page, identifier))
    page.locator('#classroom-transcript-refresh').click()
    playwright.expect(page.locator('#classroom-text-status')).to_contain_text('已有 1 / 3')
    with page.expect_download() as download:
        page.locator('#classroom-export-json').click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['transcripts'] == [first, None, None]
    assert payload['missing_sequences'] == [1, 2] and not payload['complete']
    assert payload['capture']['state'] == 'interrupted'
    with page.expect_download() as download:
        page.locator('#classroom-export-txt').click()
    text = Path(download.value.path()).read_text()
    assert first['result']['raw_text'] in text and '尚未保存转录' in text
    assert '录制状态：interrupted' in text and '已保存转录：1 / 3' in text
    assert len(calls(page, identifier)) == before
    assert page.evaluate('window.injected') is None
    identifier = prepare(page, count=1, silence=True)
    generate(page, 1)
    with page.expect_download() as download:
        page.locator('#classroom-export-json').click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['complete'] and payload['missing_sequences'] == []
    assert payload['transcripts'][0]['result']['raw_text'] == ''


def test_export_rejects_mismatched_receipt_and_does_not_replace_current_text(page):
    identifier = prepare(page, count=1)
    generate(page, 1)
    page.locator('#classroom-text-open').click()
    playwright.expect(page.locator('#classroom-transcript-output')).to_be_visible()
    before = page.locator('#classroom-raw-text').text_content()
    downloads = []; page.on('download', lambda item: downloads.append(item))
    def wrong(route):
        response = route.fetch(); payload = response.json()
        payload['transcripts'][0]['result']['raw_text'] = 'invention'
        headers = dict(response.headers); headers.pop('content-length', None)
        route.fulfill(status=response.status, headers=headers, json=payload)
    page.route(f'**/captures/{identifier}/transcripts/export?*', wrong)
    page.locator('#classroom-export-json').click()
    playwright.expect(page.locator('#classroom-export-status')).to_contain_text('原文不完整')
    assert downloads == [] and page.locator('#classroom-raw-text').text_content() == before
    playwright.expect(page.locator('#classroom-export-json')).to_be_enabled()


def test_cancelled_late_export_does_not_download_and_can_retry(page):
    identifier = prepare(page, count=1)
    generate(page, 1)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/transcripts/export?')) {
          await new Promise(resolve => { window.releaseExport = resolve; });
        }
        return response;
      };
    }''')
    downloads = []; page.on('download', lambda item: downloads.append(item))
    page.locator('#classroom-export-json').click()
    page.wait_for_function('() => !!window.releaseExport')
    page.locator('#classroom-export-cancel').click()
    page.evaluate('() => { window.releaseExport(); }')
    playwright.expect(page.locator('#classroom-export-status')).to_contain_text('取消')
    assert downloads == []
    playwright.expect(page.locator('#classroom-export-json')).to_be_enabled()
    page.reload(); reopen(page, identifier)
    with page.expect_download():
        page.locator('#classroom-export-json').click()


def test_export_disabled_until_closed_and_mobile_layout_is_bounded(page):
    prepare(page, count=1, state='open')
    playwright.expect(page.locator('#classroom-export-json')).to_be_disabled()
    page.locator('#classroom-close').click()
    playwright.expect(page.locator('#classroom-export-json')).to_be_enabled()
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


@pytest.mark.parametrize('format', ['srt', 'vtt'])
def test_subtitle_download_uses_saved_source_and_matching_audit(page, format):
    identifier = prepare(page, count=2); generate(page, 2)
    before = len(calls(page, identifier))
    with page.expect_download() as download:
        page.locator(f'#classroom-export-{format}').click()
    text = Path(download.value.path()).read_text()
    assert download.value.suggested_filename.endswith(f'-en.{format}')
    assert '&lt;script&gt;window.injected=1&lt;/script&gt;' in text
    assert '00:00:30' in text
    assert text.startswith('WEBVTT\n\n') if format == 'vtt' else text.startswith('1\n')
    playwright.expect(page.locator('#classroom-subtitle-audit')).to_be_enabled()
    with page.expect_download() as audit_download:
        page.locator('#classroom-subtitle-audit').click()
    audit = json.loads(Path(audit_download.value.path()).read_text())
    assert audit[format] == text
    assert audit['source']['capture']['capture_id'] == identifier
    assert '<script>' in audit['source']['transcripts'][0]['result']['raw_text']
    assert len(audit['cues']) == 202 and len(audit['audit']) == 202
    if format == 'vtt':
        parsed = page.evaluate("""text => new Promise((resolve, reject) => {
          const video = document.createElement('video'), track = document.createElement('track');
          const url = URL.createObjectURL(new Blob([text], {type: 'text/vtt'}));
          const timer = setTimeout(() => {cleanup(); reject(new Error('track load timeout'));}, 10000);
          function cleanup() {clearTimeout(timer); video.remove(); URL.revokeObjectURL(url);}
          track.src = url; track.kind = 'subtitles';
          track.onload = () => {
            const cues = Array.from(track.track.cues).map(cue => ({start: cue.startTime, text: cue.getCueAsHTML().textContent}));
            cleanup(); resolve(cues);
          };
          track.onerror = () => {cleanup(); reject(new Error('invalid WebVTT'));};
          video.append(track); document.body.append(video); track.track.mode = 'hidden';
        })""", text)
        assert len(parsed) == 202 and parsed[101]['start'] == 30
        assert '<script>window.injected=1</script>' in parsed[0]['text']
    assert len(calls(page, identifier)) == before
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-subtitle-audit')).to_be_disabled()


def test_subtitle_missing_source_exports_empty_caption_without_model_calls(page):
    identifier = prepare(page, count=1)
    with page.expect_download() as download:
        page.locator('#classroom-export-vtt').click()
    assert Path(download.value.path()).read_text() == 'WEBVTT\n\n'
    playwright.expect(page.locator('#classroom-export-status')).to_contain_text('1 段尚未转录')
    with page.expect_download() as download:
        page.locator('#classroom-subtitle-audit').click()
    audit = json.loads(Path(download.value.path()).read_text())
    assert audit['source']['missing_sequences'] == [0] and audit['cues'] == []
    assert calls(page, identifier) == []


def test_cancelled_subtitle_reply_does_not_download_or_retain_stale_audit(page):
    prepare(page, count=1); generate(page, 1)
    page.evaluate("""() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/transcripts/export?')) {
          window.subtitleReady = true; await new Promise(resolve => {window.releaseSubtitle = resolve;});
        }
        return response;
      };
    }""")
    downloads = []; page.on('download', lambda download: downloads.append(download))
    page.locator('#classroom-export-srt').click()
    page.wait_for_function('() => window.subtitleReady === true')
    page.locator('#classroom-export-cancel').click()
    page.evaluate('() => {window.releaseSubtitle();}')
    playwright.expect(page.locator('#classroom-export-status')).to_contain_text('取消或超时')
    playwright.expect(page.locator('#classroom-subtitle-audit')).to_be_disabled()
    assert downloads == []

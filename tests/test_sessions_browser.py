"""Real archive API flows with explicitly synthetic ASR/translation input."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    pytest.skip("Enable RUN_BROWSER_TESTS=1 for browser tests", allow_module_level=True)

from test_notes_browser import prepare_notes_ui, source_data
from test_ui_browser import page as browser_page
from test_ui_browser import playwright
from test_ui_browser import server as browser_server

from lecture_copilot.translation.models import TranslationResult, text_hash

page = browser_page
server = browser_server


def save_current(page, title="Archive roundtrip"):
    page.locator("#session-title").fill(title)
    page.locator("#session-save").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已保存")
    playwright.expect(page.locator("#session-download")).to_be_enabled()


def export(page):
    with page.expect_download() as download:
        page.locator("#session-download").click()
    return json.loads(Path(download.value.path()).read_text())


def test_save_reload_restore_continue_export_rename_delete(page):
    prepare_notes_ui(page)
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    save_current(page)
    first = export(page)
    assert first["bundle"]["source_transcript"]["raw_text"] == source_data()["raw_text"]
    assert first["bundle"]["notes"]["highlights"][1]["text"] == source_data()["segments"][1]["text"]
    page.reload()
    playwright.expect(page.locator("#session-list option")).not_to_have_count(1)
    page.locator("#session-list").select_option(first["session_id"])
    page.locator("#session-open").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("存档已打开")
    assert export(page) == first
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert page.locator("#transcript-text").text_content() == source_data()["raw_text"]
    assert page.locator("#audio-player").get_attribute("src") is None
    playwright.expect(page.locator("#transcript-language")).to_be_disabled()
    playwright.expect(page.locator("#audio-details")).to_contain_text("不包含音频")
    page.locator(".note-card button").first.click()
    playwright.expect(page.locator("#notes-status")).to_contain_text("无法定位回放")
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-status")).to_contain_text("原文摘录完成")
    page.locator("#session-rename-title").fill("Renamed archive")
    page.locator("#session-rename").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已改名")
    second = export(page)
    assert second["version"] == 2 and second["bundle"] == first["bundle"]
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#session-delete").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已删除")
    assert page.locator("#transcript-text").text_content() == source_data()["raw_text"]
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#record-start")).to_be_enabled()


def test_translation_is_saved_and_restored_without_inference(page):
    prepare_notes_ui(page)
    source = source_data()["raw_text"]
    result = TranslationResult(
        source_text=source,
        source_sha256=text_hash(source),
        translated_text="测试译文 $2,000。",
        chunks=[{"source_text": source, "translated_text": "测试译文 $2,000。"}],
        engine_version="fixture",
        model_sha256="b" * 64,
        tokenizer_sha256="c" * 64,
        inference_seconds=0.1,
    ).model_dump(mode="json")
    # Publish the same final translation event as the manual/automatic panels.
    page.evaluate(
        "data => window.dispatchEvent(new CustomEvent('translation-snapshot', {detail:data}))",
        result,
    )
    save_current(page, "Translation archive")
    saved = export(page)
    assert saved["bundle"]["translation"] == result
    page.locator("#record-clear").click()
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#translation-output")).to_be_visible()
    assert page.locator("#translation-text").text_content() == result["translated_text"]


def test_restore_never_replaces_current_audio_and_html_is_inert_mobile(page):
    prepare_notes_ui(page)
    save_current(page, '<img src=x onerror="window.injected=1">' + "长" * 100)
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("清除当前录音")
    assert page.locator("#audio-player").get_attribute("src").startswith("blob:")
    page.locator("#session-preview details").first.locator("summary").click()
    assert page.locator("#session-preview img").count() == 0
    assert page.evaluate("window.injected") is None
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_lost_save_response_retries_same_id_without_duplicate(page):
    prepare_notes_ui(page)
    ids = []

    def lost(route):
        if route.request.method != "POST":
            return route.continue_()
        ids.append(route.request.post_data_json["session_id"])
        response = route.fetch()
        if len(ids) == 1:
            route.abort("failed")
        else:
            route.fulfill(response=response)

    page.route("**/sessions", lost)
    page.locator("#session-title").fill("Lost save retry")
    page.locator("#session-save").click()
    playwright.expect(page.locator("#session-save")).to_be_enabled()
    save_current(page, "Lost save retry")
    assert len(ids) == 2 and ids[0] == ids[1]
    response = page.request.get(
        page.url.rstrip("/") + "/api/v1/sessions", params={"q": "Lost save retry"}
    ).json()
    assert response["total"] == 1


def test_stale_rename_and_delete_fail_without_destroying_saved_content(page):
    prepare_notes_ui(page)
    save_current(page, "Conflict test")
    saved = export(page)
    url = page.url.rstrip("/") + f"/api/v1/sessions/{saved['session_id']}"
    assert page.request.patch(url, data={"title": "Other tab", "expected_version": 1}).status == 200
    page.locator("#session-rename-title").fill("Stale title")
    page.locator("#session-rename").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("版本已变化")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#session-delete").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("版本已变化")
    assert page.request.get(url).json()["title"] == "Other tab"


def test_cancelled_open_cannot_restore_late_result(page):
    prepare_notes_ui(page)
    save_current(page, "Late open")
    saved = export(page)
    page.locator("#session-list").select_option(saved["session_id"])
    page.evaluate("""() => {
      const original=window.fetch;
      window.fetch=(url, options) => String(url).includes('/sessions/') && !options.method
        ? new Promise(resolve => {window.lateArchive=resolve;}) : original(url, options);
    }""")
    page.locator("#session-open").click()
    page.wait_for_function("() => !!window.lateArchive")
    page.locator("#session-cancel").click()
    corrupted = {**saved, "title": "LATE RESULT"}
    page.evaluate("data => window.lateArchive({ok:true,status:200,json:async()=>data})", corrupted)
    playwright.expect(page.locator("#session-preview-title")).not_to_have_text("LATE RESULT")
    playwright.expect(page.locator("#session-status")).to_contain_text("已停止等待")


def test_cancelled_timer_cannot_cancel_a_new_open(page):
    prepare_notes_ui(page)
    save_current(page, "Timer ownership")
    saved = export(page)
    page.locator("#session-list").select_option(saved["session_id"])
    page.clock.install()
    page.evaluate("""() => {
      const original=window.fetch; window.pendingArchive=[];
      window.fetch=(url, options) => String(url).includes('/sessions/') && !options.method
        ? new Promise(resolve => window.pendingArchive.push(resolve)) : original(url, options);
    }""")
    page.locator("#session-open").click()
    page.wait_for_function("() => window.pendingArchive.length === 1")
    page.clock.fast_forward(10000)
    page.locator("#session-cancel").click()
    page.locator("#session-open").click()
    page.wait_for_function("() => window.pendingArchive.length === 2")
    page.clock.fast_forward(5100)  # Only the cancelled operation's deadline has passed.
    playwright.expect(page.locator("#session-cancel")).to_be_visible()
    page.evaluate(
        "data => window.pendingArchive[1]({ok:true,status:200,json:async()=>data})", saved
    )
    playwright.expect(page.locator("#session-status")).to_contain_text("存档已打开")
    page.evaluate(
        "data => window.pendingArchive[0]({ok:true,status:200,json:async()=>data})",
        {**saved, "title": "OLD"},
    )
    playwright.expect(page.locator("#session-preview-title")).not_to_have_text("OLD")


@pytest.mark.parametrize("tamper", ["raw", "segment", "notes"])
def test_tampered_load_is_not_restored_or_exported(page, tamper):
    prepare_notes_ui(page)
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    save_current(page, "Tamper test " + tamper)
    saved = export(page)
    page.locator("#session-list").select_option(saved["session_id"])
    if tamper == "raw":
        saved["bundle"]["source_transcript"]["raw_text"] = "invented"
    if tamper == "segment":
        saved["bundle"]["source_transcript"]["segments"][0]["end_seconds"] = 9000
    if tamper == "notes":
        saved["bundle"]["notes"]["highlights"][0]["text"] = "invented"
    page.route("**/sessions/" + saved["session_id"], lambda r: r.fulfill(json=saved))
    page.locator("#session-open").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("校验失败")
    assert export(page)["bundle"]["source_transcript"]["raw_text"] == source_data()["raw_text"]
    assert export(page)["bundle"]["notes"]["highlights"][0]["text"] != "invented"


def import_file(page, content, filename="backup.json"):
    page.locator(".session-import-panel > summary").click()
    page.locator("#session-import-file").set_input_files(
        {
            "name": filename,
            "mimeType": "application/json",
            "buffer": content,
        }
    )


def test_export_import_new_copy_and_restore_deleted_archive(page):
    prepare_notes_ui(page)
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    save_current(page, "Import roundtrip")
    original = export(page)
    page.set_viewport_size({"width": 390, "height": 844})
    page.once("dialog", lambda d: d.accept())
    page.locator("#session-delete").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已删除")
    import_file(page, json.dumps(original).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已导入新存档")
    imported = export(page)
    assert imported["session_id"] != original["session_id"]
    assert imported["bundle"] == original["bundle"]
    playwright.expect(page.locator("#session-import")).to_be_disabled()
    page.locator("#record-clear").click()
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    assert (
        page.locator("#transcript-text").text_content()
        == original["bundle"]["source_transcript"]["raw_text"]
    )


@pytest.mark.parametrize("content", [b"{broken", b"\xffinvalid", b"{}"])
def test_invalid_import_never_replaces_current_archive(page, content):
    prepare_notes_ui(page)
    save_current(page, "Keep existing archive")
    original = export(page)
    import_file(page, content)
    playwright.expect(page.locator("#session-status")).to_contain_text("存档")
    playwright.expect(page.locator("#session-import")).to_be_disabled()
    assert export(page) == original


def test_import_lost_response_reuses_creation_id(page):
    prepare_notes_ui(page)
    save_current(page, "Import lost response")
    original = export(page)
    import_file(page, json.dumps(original).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    requests = []

    def lost(route):
        requests.append(route.request.post_data_buffer)
        response = route.fetch()
        if len(requests) == 1:
            route.abort("failed")
        else:
            route.fulfill(response=response)

    page.route("**/sessions/import", lost)
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已导入新存档")
    import re

    ids = [re.search(rb'name="session_id"\r\n\r\n([^\r]+)', body).group(1) for body in requests]
    assert len(ids) == 2 and ids[0] == ids[1]
    result = page.request.get(
        page.url.rstrip("/") + "/api/v1/sessions", params={"q": "Import lost response"}
    ).json()
    assert result["total"] == 2  # Original and exactly one imported copy.


def test_server_rejects_unknown_fields_without_silent_data_loss(page):
    prepare_notes_ui(page)
    save_current(page, "Unknown schema field")
    original = export(page)
    original["bundle"]["source_transcript"]["future_annotation"] = "PRIVATE unsupported meaning"
    import_file(page, json.dumps(original).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("校验失败")
    assert "future_annotation" not in export(page)["bundle"]["source_transcript"]


def test_import_stale_course_links_require_explicit_removal(page):
    from test_notes_browser import attach_course

    prepare_notes_ui(page)
    _, course_id = attach_course(page)
    page.locator("#notes-course").check()
    page.locator("#notes-button").click()
    playwright.expect(page.locator("#notes-output")).to_be_visible()
    save_current(page, "Historical import")
    original = export(page)
    assert (
        page.request.patch(
            page.url.rstrip("/") + f"/api/v1/courses/{course_id}/reviews",
            data={
                "expected_version": 2,
                "category": "glossary",
                "item_index": 0,
                "label": "Changed",
                "value": "New review",
            },
        ).status
        == 200
    )
    import_file(page, json.dumps(original).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("版本已变化")
    page.locator("#session-import-omit-links").check()
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("课件关联已按选择移除")
    imported = export(page)
    expected = original["bundle"]
    expected["notes"]["course_links"] = None
    assert imported["bundle"] == expected


def test_import_rejects_returned_content_that_differs_from_file(page):
    prepare_notes_ui(page)
    save_current(page, "Import response integrity")
    original = export(page)
    import_file(page, json.dumps(original).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()

    def corrupt(route):
        response = route.fetch()
        data = response.json()
        source = data["bundle"]["source_transcript"]
        source["segments"][0]["text"] = " invented replacement"
        source["raw_text"] = "".join(s["text"] for s in source["segments"])
        route.fulfill(json=data)

    page.route("**/sessions/import", corrupt)
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("与文件不一致")
    assert export(page) == original


def restore_playable_archive(page, content=None, transcript_segments=None):
    import hashlib
    import io
    import wave
    from uuid import uuid4

    from lecture_copilot.notes.models import NotesRequest
    from lecture_copilot.notes.service import ExtractiveNotesService

    if content is None:
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b"\0\0" * 8000 * 30)
        content = output.getvalue()
    source = source_data()
    if transcript_segments is not None:
        source["segments"] = transcript_segments
        source["raw_text"] = "".join(segment["text"] for segment in transcript_segments)
    source["source"].update(size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
    notes = ExtractiveNotesService().extract(NotesRequest(transcript=source))
    identifier = str(uuid4())
    response = page.request.post(
        page.url.rstrip("/") + "/api/v1/sessions",
        data={
            "session_id": identifier,
            "title": "Audio attachment " + identifier,
            "bundle": {
                "schema_version": "1",
                "source_transcript": source,
                "notes": notes.model_dump(mode="json"),
            },
        },
    )
    assert response.status == 200
    page.reload()
    playwright.expect(page.locator(f'#session-list option[value="{identifier}"]')).to_have_count(1)
    page.locator("#session-list").select_option(identifier)
    page.locator("#session-open").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("存档已打开")
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#audio-attach-panel")).to_be_visible()
    return content, response.json()


def attach_audio(page, content):
    page.locator("#audio-attach-file").set_input_files(
        {"name": "renamed.wav", "mimeType": "audio/wav", "buffer": content}
    )


def test_verified_audio_restores_seek_without_changing_archive_or_upload(page):
    content, saved = restore_playable_archive(page)
    uploads = []
    page.on("request", lambda r: uploads.append(r.url) if r.method == "POST" else None)
    page.set_viewport_size({"width": 390, "height": 844})
    attach_audio(page, content)
    playwright.expect(page.locator("#audio-attach-status")).to_contain_text("校验通过")
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator(".note-card button").nth(1).click()
    page.wait_for_function("() => document.getElementById('audio-player').currentTime >= 5")
    playwright.expect(page.locator("#transcribe-button")).to_be_disabled()
    assert not uploads
    assert export(page) == saved
    url = page.locator("#audio-player").get_attribute("src")
    for wrong in [b"short", bytes([content[0] ^ 1]) + content[1:]]:
        attach_audio(page, wrong)
        playwright.expect(page.locator("#audio-attach-status")).to_contain_text("不符")
        assert page.locator("#audio-player").get_attribute("src") == url
    page.evaluate("""() => {
        window.revoked = [];
        const revoke = URL.revokeObjectURL.bind(URL);
        URL.revokeObjectURL = url => { window.revoked.push(url); revoke(url); };
    }""")
    attach_audio(page, content)
    playwright.expect(page.locator("#audio-attach-status")).to_contain_text("校验通过")
    assert url in page.evaluate("window.revoked")
    second = page.locator("#audio-player").get_attribute("src")
    page.locator("#record-clear").click()
    assert second in page.evaluate("window.revoked")
    assert page.locator("#audio-player").get_attribute("src") is None
    playwright.expect(page.locator("#audio-attach-panel")).to_be_hidden()


@pytest.mark.parametrize("action", ["clear", "replace", "pagehide"])
def test_late_audio_hash_cannot_attach_to_changed_workspace(page, action):
    content, _ = restore_playable_archive(page)
    page.evaluate("""() => {
        const digest = crypto.subtle.digest.bind(crypto.subtle);
        crypto.subtle.digest = async (...args) => {
            const result = await digest(...args);
            await new Promise(resolve => { window.finishHash = resolve; });
            return result;
        };
    }""")
    attach_audio(page, content)
    page.wait_for_function("() => typeof window.finishHash === 'function'")
    if action == "clear":
        page.locator("#record-clear").click()
    elif action == "replace":
        attach_audio(page, b"wrong")
        playwright.expect(page.locator("#audio-attach-status")).to_contain_text("不符")
    else:
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    page.evaluate("window.finishHash()")
    page.evaluate("() => new Promise(resolve => setTimeout(resolve, 100))")
    assert page.locator("#audio-player").get_attribute("src") is None
    if action == "replace":
        playwright.expect(page.locator("#audio-attach-status")).to_contain_text("不符")


def test_matching_but_undecodable_audio_reports_playback_failure(page):
    content, saved = restore_playable_archive(page, b"not a playable audio file")
    attach_audio(page, content)
    playwright.expect(page.locator("#audio-attach-status")).to_contain_text("无法解码")
    assert export(page) == saved
    playwright.expect(page.locator("#audio-download")).to_be_visible()


def persist_audio(page, content):
    attach_audio(page, content)
    playwright.expect(page.locator("#session-audio-save")).to_be_enabled()
    page.locator("#session-audio-save").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并保存")
    playwright.expect(page.locator("#session-audio-save")).to_be_disabled()


def reopen_archive(page, identifier):
    page.reload()
    playwright.expect(page.locator(f'#session-list option[value="{identifier}"]')).to_have_count(1)
    page.locator("#session-list").select_option(identifier)
    page.locator("#session-open").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("存档已打开")


def test_persisted_audio_survives_reload_auto_restores_seek_and_delete(page):
    content, saved = restore_playable_archive(page)
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    attach_audio(page, content)
    playwright.expect(page.locator("#session-audio-save")).to_be_enabled()
    assert posts == []  # File selection alone stays local.
    page.locator("#session-audio-save").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并保存")
    assert len(posts) == 1 and posts[0].endswith("/audio")
    assert export(page) == saved
    reopen_archive(page, saved["session_id"])
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并恢复回放")
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")
    page.locator(".note-card button").nth(1).click()
    page.wait_for_function("() => document.getElementById('audio-player').currentTime >= 5")
    playwright.expect(page.locator("#transcribe-button")).to_be_disabled()
    assert export(page) == saved
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    messages = []
    page.once("dialog", lambda dialog: (messages.append(dialog.message), dialog.accept()))
    page.locator("#session-delete").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已删除")
    assert "原音频" in messages[0]
    assert (
        page.request.get(
            page.url.rstrip("/") + f"/api/v1/sessions/{saved['session_id']}/audio"
        ).status
        == 404
    )
    # An already loaded page-local copy is still available until workspace clear.
    assert page.locator("#audio-player").get_attribute("src").startswith("blob:")


def test_audio_lost_upload_response_retries_without_duplicates_or_text_changes(page):
    content, saved = restore_playable_archive(page)
    attach_audio(page, content)
    playwright.expect(page.locator("#session-audio-save")).to_be_enabled()
    attempts = []

    def lost(route):
        attempts.append(route.request.method)
        response = route.fetch()
        if len(attempts) == 1:
            route.abort("failed")
        else:
            route.fulfill(response=response)

    page.route(f"**/sessions/{saved['session_id']}/audio", lost)
    page.locator("#session-audio-save").click()
    playwright.expect(page.locator("#session-audio-save")).to_be_enabled()
    page.locator("#session-audio-save").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并保存")
    assert attempts == ["POST", "POST"]
    assert export(page) == saved


@pytest.mark.parametrize("action", ["clear", "cancel", "manual_attachment"])
def test_late_persisted_audio_response_cannot_replace_changed_workspace(page, action):
    content, saved = restore_playable_archive(page)
    persist_audio(page, content)
    page.locator("#record-clear").click()
    page.add_init_script("""(() => {
        const real = window.fetch;
        window.fetch = async (url, options) => {
            const response = await real(url, options);
            if (String(url).endsWith('/audio') && (!options || options.method !== 'POST')) {
                await new Promise(resolve => { window.releaseAudio = resolve; });
            }
            return response;
        };
    })();""")
    reopen_archive(page, saved["session_id"])
    page.locator("#session-restore").click()
    page.wait_for_function("() => typeof window.releaseAudio === 'function'")
    manual = None
    if action == "clear":
        page.locator("#record-clear").click()
    elif action == "cancel":
        page.locator("#session-cancel").click()
    else:
        attach_audio(page, content)
        playwright.expect(page.locator("#audio-attach-status")).to_contain_text("校验通过")
        manual = page.locator("#audio-player").get_attribute("src")
    page.evaluate("window.releaseAudio()")
    if action == "manual_attachment":
        playwright.expect(page.locator("#session-status")).to_contain_text("未关联迟到")
        assert page.locator("#audio-player").get_attribute("src") == manual
    else:
        playwright.expect(page.locator("#session-restore")).to_be_enabled()
        assert page.locator("#audio-player").get_attribute("src") is None


def test_cancelling_during_saved_audio_hash_does_not_attach_late_result(page):
    content, saved = restore_playable_archive(page)
    persist_audio(page, content)
    page.locator("#record-clear").click()
    reopen_archive(page, saved["session_id"])
    page.evaluate("size => { window.audioHashSize = size; }", len(content))
    page.evaluate("""() => {
        const digest = crypto.subtle.digest.bind(crypto.subtle);
        crypto.subtle.digest = async (algorithm, bytes) => {
            const result = await digest(algorithm, bytes);
            if (bytes.byteLength === window.audioHashSize) await new Promise(resolve => { window.releaseAudioHash = resolve; });
            return result;
        };
    }""")
    page.locator("#session-restore").click()
    page.wait_for_function("() => typeof window.releaseAudioHash === 'function'")
    page.locator("#session-cancel").click()
    page.evaluate("window.releaseAudioHash()")
    playwright.expect(page.locator("#audio-attach-status")).to_contain_text("已取消")
    assert page.locator("#audio-player").get_attribute("src") is None


@pytest.mark.parametrize("tamper", ["bytes", "length", "metadata"])
def test_invalid_saved_audio_response_never_becomes_playback_source(page, tamper):
    content, saved = restore_playable_archive(page)
    persist_audio(page, content)
    page.locator("#record-clear").click()

    def corrupt(route):
        if tamper == "metadata":
            response = route.fetch()
            data = response.json()
            data["source"]["sha256"] = "d" * 64
            route.fulfill(json=data)
        else:
            wrong = content[:-1] + b"1" if tamper == "bytes" else content[:-1]
            route.fulfill(body=wrong, content_type="audio/wav")

    suffix = "/audio/info" if tamper == "metadata" else "/audio"
    page.route(f"**/sessions/{saved['session_id']}{suffix}", corrupt)
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#session-status")).to_contain_text(
        "校验失败" if tamper != "bytes" else "不符"
    )
    assert page.locator("#audio-player").get_attribute("src") is None
    assert export(page) == saved


def test_json_import_does_not_duplicate_persisted_audio_attachment(page):
    content, saved = restore_playable_archive(page)
    persist_audio(page, content)
    import_file(page, json.dumps(saved).encode())
    playwright.expect(page.locator("#session-import")).to_be_enabled()
    page.locator("#session-import").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("已导入新存档")
    copied = export(page)
    info = page.request.get(
        page.url.rstrip("/") + f"/api/v1/sessions/{copied['session_id']}/audio/info"
    ).json()
    assert not info["stored"] and copied["bundle"] == saved["bundle"]


def test_current_recording_can_save_its_exact_original_audio(page):
    import hashlib

    page.route(
        "**/ui/config", lambda r: r.fulfill(json={**r.fetch().json(), "asr_available": True})
    )
    page.reload()
    page.locator("#record-start").click()
    playwright.expect(page.locator("#audio-clock")).not_to_have_text("00:00")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#transcribe-button")).to_be_enabled()
    with page.expect_download() as download:
        page.locator("#audio-download").click()
    content = Path(download.value.path()).read_bytes()
    source = source_data()
    source["source"] = {
        "filename": download.value.suggested_filename,
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    source["segments"] = [
        {"start_seconds": 0, "end_seconds": 1, "text": " Synthetic captured original."}
    ]
    source["raw_text"] = source["segments"][0]["text"]
    page.route("**/audio/transcribe", lambda r: r.fulfill(json=source))
    page.locator("#transcribe-button").click()
    playwright.expect(page.locator("#transcript-output")).to_be_visible()
    save_current(page, "Original captured audio")
    saved = export(page)
    page.locator("#session-audio-save").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并保存")
    result = page.request.get(
        page.url.rstrip("/") + f"/api/v1/sessions/{saved['session_id']}/audio"
    )
    assert result.status == 200 and result.body() == content
    reopen_archive(page, saved["session_id"])
    page.locator("#session-restore").click()
    playwright.expect(page.locator("#session-status")).to_contain_text("原音频已校验并恢复回放")
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")


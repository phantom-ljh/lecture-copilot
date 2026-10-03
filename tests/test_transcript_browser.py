"""Original-transcript navigation, with synthetic ASR and real local audio playback."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    pytest.skip("Enable RUN_BROWSER_TESTS=1 for browser tests", allow_module_level=True)

from test_notes_browser import prepare_notes_ui, source_data
from test_sessions_browser import attach_audio, export, restore_playable_archive
from test_ui_browser import page as browser_page
from test_ui_browser import playwright
from test_ui_browser import server as browser_server

page = browser_page
server = browser_server


def restore_source(page, texts):
    source = source_data()
    source["segments"] = [
        {"start_seconds": i * 0.05, "end_seconds": (i + 1) * 0.05, "text": text}
        for i, text in enumerate(texts)
    ]
    source["raw_text"] = "".join(texts)
    source["duration_seconds"] = max(1, len(texts) * 0.05)
    assert page.evaluate("source => window.LectureRecorder.restore(source)", source)
    return source


def test_search_is_literal_local_and_preserves_original_exports(page):
    prepare_notes_ui(page)
    posts = []
    page.on(
        "request", lambda request: posts.append(request.url) if request.method == "POST" else None
    )
    original = page.locator("#transcript-text").text_content()
    search = page.get_by_role("searchbox", name="搜索原始片段")
    search.fill("PAYMENT")
    playwright.expect(page.locator(".transcript-segment")).to_have_count(1)
    playwright.expect(page.locator(".transcript-segment p")).to_have_text(
        source_data()["segments"][1]["text"]
    )
    playwright.expect(page.locator(".transcript-segment button")).to_contain_text("片段 2")
    assert page.locator("#transcript-text").text_content() == original
    with page.expect_download() as download:
        page.locator("#transcript-download").click()
    assert json.loads(Path(download.value.path()).read_text()) == source_data()
    assert not posts
    search.fill(".*")
    playwright.expect(page.locator(".transcript-segment")).to_have_count(0)
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("没有匹配")
    page.locator("#transcript-search-clear").click()
    playwright.expect(search).to_be_focused()
    playwright.expect(page.locator(".transcript-segment")).to_have_count(3)


def test_unicode_whitespace_and_markup_are_displayed_as_original_text(page):
    texts = ["  中文🙂 [cost].*\n\t", '<img src=x onerror="window.injected=1">', " Alpha", "Beta "]
    restore_source(page, texts)
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#transcript-search").fill(" 中文🙂 ")
    playwright.expect(page.locator(".transcript-segment p")).to_have_text(texts[0])
    page.locator("#transcript-search").fill("onerror")
    playwright.expect(page.locator(".transcript-segment p")).to_have_text(texts[1])
    assert page.locator("#transcript-segments img").count() == 0
    assert page.evaluate("window.injected") is None
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#transcript-search").fill("AlphaBeta")
    playwright.expect(page.locator(".transcript-segment")).to_have_count(0)
    page.locator("#transcript-search").fill("   ")
    playwright.expect(page.locator(".transcript-segment")).to_have_count(4)


def test_large_transcript_has_bounded_rows_stable_indices_and_page_reset(page):
    restore_source(page, [f" Original segment {i + 1}." for i in range(5000)])
    playwright.expect(page.locator(".transcript-segment")).to_have_count(50)
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 1 / 100 页")
    playwright.expect(page.locator("#transcript-prev")).to_be_disabled()
    page.locator("#transcript-next").click()
    playwright.expect(page.locator(".transcript-segment button").first).to_contain_text("片段 51")
    page.locator("#transcript-prev").click()
    playwright.expect(page.locator(".transcript-segment button").first).to_contain_text("片段 1")
    page.locator("#transcript-search").fill("segment 49")
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("匹配 111 / 5000")
    page.locator("#transcript-next").click()
    page.locator("#transcript-next").click()
    playwright.expect(page.locator(".transcript-segment")).to_have_count(11)
    playwright.expect(page.locator("#transcript-next")).to_be_disabled()
    playwright.expect(page.locator(".transcript-segment button").last).to_contain_text("片段 4999")
    page.locator("#transcript-search").fill("segment 5000.")
    playwright.expect(page.locator(".transcript-segment")).to_have_count(1)
    playwright.expect(page.locator(".transcript-segment button")).to_contain_text("片段 5000")
    playwright.expect(page.locator("#transcript-prev")).to_be_disabled()
    page.locator("#record-clear").click()
    assert page.locator("#transcript-search").input_value() == ""
    playwright.expect(page.locator(".transcript-segment")).to_have_count(0)
    restore_source(page, [" A different original."])
    playwright.expect(page.locator(".transcript-segment p")).to_have_text(" A different original.")
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 1 / 1 页")


def test_empty_transcript_has_no_navigation_or_search(page):
    restore_source(page, [])
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("没有可浏览")
    for selector in ["#transcript-search", "#transcript-prev", "#transcript-next"]:
        playwright.expect(page.locator(selector)).to_be_disabled()
    playwright.expect(page.locator(".transcript-segment")).to_have_count(0)


def test_archive_timestamp_keyboard_seek_after_verified_audio_attachment(page):
    content, saved = restore_playable_archive(page)
    page.locator("#transcript-search").fill("payment")
    button = page.locator(".transcript-segment button")
    button.focus()
    page.keyboard.press("Enter")
    playwright.expect(page.locator("#transcript-seek-status")).to_contain_text("无法定位回放")
    attach_audio(page, content)
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.getElementById('audio-player').currentTime >= 5")
    playwright.expect(page.locator("#transcript-seek-status")).to_contain_text("原始片段 2")
    assert export(page) == saved
    playwright.expect(page.locator("#notes-output")).to_be_visible()


@pytest.mark.parametrize("action", ["clear", "replace_audio", "new_seek"])
def test_rejected_old_play_request_cannot_overwrite_new_status(page, action):
    content, _ = restore_playable_archive(page)
    attach_audio(page, content)
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")
    page.evaluate("""() => {
        const player = document.getElementById('audio-player');
        player.play = () => new Promise((resolve, reject) => { window.rejectPlay = reject; });
    }""")
    page.locator(".transcript-segment button").first.click()
    page.evaluate("() => { window.rejectOldPlay = window.rejectPlay; }")
    playwright.expect(page.locator("#transcript-seek-status")).to_contain_text("原始片段 1")
    if action == "clear":
        page.locator("#record-clear").click()
    elif action == "replace_audio":
        attach_audio(page, content)
        playwright.expect(page.locator("#audio-attach-status")).to_contain_text("校验通过")
    else:
        page.locator(".transcript-segment button").nth(1).click()
    expected = page.locator("#transcript-seek-status").text_content()
    page.evaluate("window.rejectOldPlay(new Error('synthetic blocked playback'))")
    assert page.locator("#transcript-seek-status").text_content() == expected


def test_playback_rejection_and_seek_exception_are_actionable(page):
    content, _ = restore_playable_archive(page)
    attach_audio(page, content)
    page.wait_for_function("() => document.getElementById('audio-player').readyState >= 1")
    page.evaluate(
        "() => { document.getElementById('audio-player').play = () => Promise.reject(new Error('blocked')); }"
    )
    page.locator(".transcript-segment button").first.click()
    playwright.expect(page.locator("#transcript-seek-status")).to_contain_text(
        "请使用播放器开始回放"
    )
    page.evaluate("""Object.defineProperty(document.getElementById('audio-player'), 'currentTime', {
        set() { throw new Error('cannot seek'); }, configurable: true
    })""")
    page.locator(".transcript-segment button").first.click()
    playwright.expect(page.locator("#transcript-seek-status")).to_contain_text("暂时无法定位")

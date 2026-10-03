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


def move_playhead(page, seconds):
    page.evaluate(
        "seconds => { const audio = document.getElementById('audio-player'); audio.pause(); audio.currentTime = seconds; }",
        seconds,
    )
    page.wait_for_function(
        "seconds => Math.abs(document.getElementById('audio-player').currentTime - seconds) < 0.02",
        arg=seconds,
    )


def test_playback_highlights_original_segment_without_changing_archive(page):
    content, saved = restore_playable_archive(page)
    playwright.expect(page.locator("#transcript-follow")).to_be_disabled()
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    playwright.expect(page.locator("#transcript-follow")).not_to_be_checked()
    move_playhead(page, 7)
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 2")
    playwright.expect(page.locator(".is-current button")).to_have_attribute("aria-current", "time")
    assert export(page) == saved
    move_playhead(page, 18)
    playwright.expect(page.locator(".is-current")).to_have_count(0)
    playwright.expect(page.locator("#transcript-playback-status")).to_contain_text(
        "不代表录音没有声音"
    )
    move_playhead(page, 1)
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 1")


def test_follow_is_opt_in_and_manual_paging_disables_it(page):
    source = [
        {"start_seconds": i * 0.2, "end_seconds": (i + 1) * 0.2, "text": f" Segment {i + 1}."}
        for i in range(120)
    ]
    content, _ = restore_playable_archive(page, transcript_segments=source)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    move_playhead(page, 20.1)
    playwright.expect(page.locator("#transcript-playback-status")).to_contain_text("不在当前页")
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 1 / 3 页")
    page.locator("#transcript-follow").check()
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 3 / 3 页")
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 101")
    assert page.locator(".transcript-segment").count() == 20
    page.locator("#transcript-prev").click()
    playwright.expect(page.locator("#transcript-follow")).not_to_be_checked()
    move_playhead(page, 1)
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 2 / 3 页")
    page.locator("#transcript-follow").check()
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 1 / 3 页")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_follow_respects_search_and_reports_excluded_segment(page):
    content, _ = restore_playable_archive(page)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    move_playhead(page, 7)
    page.locator("#transcript-follow").check()
    page.locator("#transcript-search").fill("depreciation")
    playwright.expect(page.locator(".is-current")).to_have_count(0)
    playwright.expect(page.locator("#transcript-playback-status")).to_contain_text(
        "未包含在搜索结果"
    )
    assert page.locator("#transcript-search").input_value() == "depreciation"
    playwright.expect(page.locator("#transcript-follow")).to_be_checked()
    page.locator("#transcript-search-clear").click()
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 2")


def test_overlapping_timestamps_resume_covering_segment_after_shorter_one_ends(page):
    source = [
        {"start_seconds": 0, "end_seconds": 12, "text": " Long overlapping source."},
        {"start_seconds": 2, "end_seconds": 4, "text": " Earlier tie."},
        {"start_seconds": 2, "end_seconds": 6, "text": " Later tie."},
        {"start_seconds": 6, "end_seconds": 6, "text": " Zero-length source."},
    ]
    content, _ = restore_playable_archive(page, transcript_segments=source)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    move_playhead(page, 3)
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 3")
    move_playhead(page, 6)
    playwright.expect(page.locator(".is-current button")).to_contain_text("片段 1")
    move_playhead(page, 12)
    playwright.expect(page.locator(".is-current")).to_have_count(0)


def test_follow_resets_on_audio_replacement_and_workspace_clear(page):
    content, _ = restore_playable_archive(page)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    page.locator("#transcript-follow").check()
    move_playhead(page, 7)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).not_to_be_checked()
    page.locator("#record-clear").click()
    playwright.expect(page.locator("#transcript-follow")).to_be_disabled()
    playwright.expect(page.locator(".is-current")).to_have_count(0)
    restore_source(page, [" New source."])
    playwright.expect(page.locator("#transcript-follow")).not_to_be_checked()
    playwright.expect(page.locator("#transcript-follow")).to_be_disabled()


def test_auto_page_change_preserves_keyboard_focus_by_turning_follow_off(page):
    source = [
        {"start_seconds": i * 0.2, "end_seconds": (i + 1) * 0.2, "text": f" Segment {i + 1}."}
        for i in range(120)
    ]
    content, _ = restore_playable_archive(page, transcript_segments=source)
    attach_audio(page, content)
    playwright.expect(page.locator("#transcript-follow")).to_be_enabled()
    page.locator("#transcript-follow").check()
    button = page.locator(".transcript-segment button").first
    button.focus()
    move_playhead(page, 20.1)
    playwright.expect(page.locator("#transcript-follow")).not_to_be_checked()
    playwright.expect(page.locator("#transcript-search-info")).to_contain_text("第 1 / 3 页")
    playwright.expect(button).to_be_focused()

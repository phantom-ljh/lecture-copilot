"""Opt-in live processing with synthetic providers and real capture persistence."""
from test_classroom_browser import inject, reopen, start
from test_classroom_summaries_browser import calls, configure
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def begin(page, enabled=True):
    configure(page)
    playwright.expect(page.locator('#classroom-live-enabled')).to_be_enabled()
    if enabled:
        page.locator('#classroom-live-enabled').check()
    start(page)
    return page.evaluate('window.testCapture.id')


def append(page, count):
    inject(page, 480000)
    page.wait_for_function('n => window.testCapture.saved.chunk_count >= n', arg=count)


def stop(page):
    page.locator('#classroom-stop').click()
    page.wait_for_function("() => window.testCapture.phase === 'done'")


def test_live_full_window_then_closed_tail_keeps_original_sources(page):
    identifier = begin(page)
    for count in range(1, 5):
        append(page, count)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    assert page.evaluate('window.testCapture.phase') == 'recording'
    assert [c['end_sequence'] for c in calls(page, identifier)] == [3]
    playwright.expect(page.locator('#classroom-live-points blockquote')).to_have_count(2)
    assert page.evaluate('window.injected') is None
    playwright.expect(page.locator('#classroom-live-language')).to_be_disabled()
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    inject(page, 1600)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    record = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}').json()
    # The real worklet also flushes its microphone tail after the injected short chunk.
    assert record['state'] == 'completed' and 5 <= record['chunk_count'] <= 6
    assert record['chunks'][4]['sample_count'] == 1600
    assert [c['end_sequence'] for c in calls(page, identifier)] == [3, record['chunk_count'] - 1]
    summary = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/summaries/export?language=en').json()
    assert len(summary['entries']) == 2
    assert summary['entries'][0]['summary']['source']['sources'][0]['audio_sha256'] == record['chunks'][0]['sha256']


def test_model_failure_pauses_processing_while_audio_continues_then_retries(page):
    identifier = begin(page)
    pattern = f'**/captures/{identifier}/chunks/0/transcript'
    page.route(pattern, lambda route: route.fulfill(status=502, json={'detail': 'synthetic failure'})
               if route.request.method == 'POST' else route.continue_())
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理已暂停')
    append(page, 2)
    assert page.evaluate('window.testCapture.phase') == 'recording'
    assert calls(page, identifier) == []
    page.unroute(pattern)
    page.locator('#classroom-live-retry').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段文字', timeout=15000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    assert len(calls(page, identifier)) == 1


def test_default_off_and_refresh_require_explicit_resume(page):
    identifier = begin(page, enabled=False)
    append(page, 1)
    stop(page)
    assert calls(page, identifier) == []
    raw_calls = page.request.get(page.url.rstrip('/') + '/test-asr-calls').json()
    assert not any(identifier in c['filename'] for c in raw_calls)
    identifier = begin(page)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 1 段文字', timeout=15000)
    page.locator('#classroom-live-cancel').click()
    append(page, 2)
    stop(page)
    page.reload(); reopen(page, identifier)
    assert calls(page, identifier) == []
    playwright.expect(page.locator('#classroom-live-resume')).to_be_enabled()
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    assert len(calls(page, identifier)) == 1

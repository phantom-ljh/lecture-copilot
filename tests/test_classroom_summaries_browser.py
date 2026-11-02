"""Actual summary persistence and UI lifecycle, using explicit synthetic model output."""
import json
from pathlib import Path

from test_classroom_transcripts_browser import generate, prepare, reopen
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def configure(page, *, translation=False, summary=True, asr=True):
    def route_config(route):
        response = route.fetch(); value = response.json()
        value.update(asr_available=asr, summary_available=summary, translation_available=translation)
        route.fulfill(response=response, json=value)
    page.unroute('**/ui/config')
    page.route('**/ui/config', route_config)
    page.reload()
    # These cross-feature tests explicitly exercise advanced classroom controls.
    # Select the view after reload rather than relying on the fixture's
    # DOMContentLoaded click during consecutive navigations.
    page.locator('[data-workspace-target="all"]').click()
    page.locator('#classroom-options > summary').click()


def setup(page, count=5, silence=False):
    identifier = prepare(page, count=count, silence=silence)
    configure(page); reopen(page, identifier); generate(page, count)
    playwright.expect(page.locator('#classroom-summarize')).to_be_enabled()
    return identifier


def summarize(page, count=2):
    page.locator('#classroom-summarize').click()
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text(f'已有摘要 {count} 窗', timeout=15000)
    playwright.expect(page.locator('#classroom-summary-refresh')).to_be_enabled()


def calls(page, identifier):
    return [c for c in page.request.get(page.url.rstrip('/') + '/test-summary-calls').json() if c['capture_id'] == identifier]


def test_generate_quote_seek_mobile_export_and_restore_without_model(page):
    identifier = setup(page); summarize(page)
    assert [c['end_sequence'] for c in calls(page, identifier)] == [3, 4]
    page.locator('#classroom-summary-window').select_option('4')
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-points > article blockquote')).to_have_count(2)
    playwright.expect(page.locator('#classroom-summary-points > details blockquote')).to_have_count(99)
    playwright.expect(page.locator('#classroom-summary-info')).to_contain_text('120.00–150.00')
    playwright.expect(page.locator('#classroom-summary-points')).to_contain_text('测试中文归纳 <img')
    assert page.evaluate('window.injected') is None
    page.locator('#classroom-summary-points button').first.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-4.wav')
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    for selector in ['#classroom-summary-download', '#classroom-summary-export']:
        with page.expect_download() as download: page.locator(selector).click()
        value = json.loads(Path(download.value.path()).read_text())
        if selector.endswith('export'):
            assert value['kind'] == 'classroom_cited_summaries' and len(value['entries']) == 2
            assert value['entries'][1]['summary']['source']['sources'][0]['sequence'] == 4
        else:
            assert value['source']['segments'][0]['text'].startswith(' original ')
    page.unroute('**/ui/config'); page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('本地摘要模型未配置')
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-output')).to_be_visible()
    assert len(calls(page, identifier)) == 2


def test_failure_reload_resume_skips_committed_window(page):
    identifier = setup(page)
    pattern = f'**/captures/{identifier}/summaries/4'
    page.route(pattern, lambda route: route.fulfill(status=502, json={'detail': 'synthetic failure'})
               if route.request.method == 'POST' else route.continue_())
    page.locator('#classroom-summarize').click()
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('处理已停止')
    assert len(calls(page, identifier)) == 1
    page.unroute(pattern); page.reload(); reopen(page, identifier); summarize(page)
    assert [c['end_sequence'] for c in calls(page, identifier)] == [3, 4]


def test_cancelled_late_generation_locks_mutations_then_stops_next_window(page):
    identifier = setup(page)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).endsWith('/summaries/3')) {
          window.summaryReady = true; await new Promise(resolve => { window.releaseSummary = resolve; });
        }
        return response;
      };
    }''')
    page.locator('#classroom-summarize').click(); page.wait_for_function('() => window.summaryReady')
    for selector in ['#classroom-delete', '#classroom-transcribe', '#classroom-extract', '#classroom-language']:
        playwright.expect(page.locator(selector)).to_be_disabled()
    page.locator('#classroom-summary-cancel').click(); page.evaluate('() => window.releaseSummary()')
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('已停止等待')
    assert len(calls(page, identifier)) == 1
    page.locator('#classroom-summary-refresh').click()
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('已有摘要 1 窗')
    summarize(page); assert len(calls(page, identifier)) == 2


def test_changed_native_quote_is_rejected_and_languages_remain_separate(page):
    identifier = setup(page, count=1); summarize(page, 1)
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-output')).to_be_visible()
    pattern = f'**/captures/{identifier}/chunks/0/transcript?language=en'
    def changed(route):
        response = route.fetch(); value = response.json()
        value['result']['segments'][0]['text'] = 'invention'
        value['result']['raw_text'] = ''.join(s['text'] for s in value['result']['segments'])
        route.fulfill(response=response, json=value)
    page.route(pattern, changed)
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('完整转录不一致')
    playwright.expect(page.locator('#classroom-summary-output')).to_be_hidden()
    page.unroute(pattern)
    page.locator('#classroom-language').select_option('zh')
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('缺少原文 1 窗')
    generate(page, 1); summarize(page, 1)
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-points > article blockquote')).to_contain_text(['原始中文', '原始中文'])


def test_empty_window_has_explicit_message_and_no_model_call(page):
    identifier = setup(page, count=1, silence=True); summarize(page, 1)
    assert calls(page, identifier) == []
    page.locator('#classroom-summary-open').click()
    playwright.expect(page.locator('#classroom-summary-points')).to_contain_text('无可总结文字')

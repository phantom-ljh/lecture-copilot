"""Whole classroom retrieval uses exact persisted synthetic sources and audio."""
import json
from pathlib import Path

import pytest
from test_classroom_transcripts_browser import generate, prepare
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def find(page, count):
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text(f'匹配 {count} 条', timeout=15000)
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()


def test_whole_class_pagination_range_audio_export_and_mobile(page):
    identifier = prepare(page, count=2); generate(page, 2)
    page.locator('#classroom-search-query').fill('ORIGINAL')
    find(page, 202)
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(20)
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('<script>')
    assert page.evaluate('window.injected') is None
    page.locator('#classroom-search-next').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('第 2 页')
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('原句索引 20')
    page.locator('#classroom-search-range').check()
    page.locator('#classroom-search-start').fill('30')
    page.locator('#classroom-search-end').fill('30.1')
    find(page, 1)
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('原句跨越选择范围')
    page.locator('#classroom-search-results button').first.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-1.wav')
    with page.expect_download() as download:
        page.locator('#classroom-search-download').click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['hits'][0]['sequence'] == 1 and payload['hits'][0]['start_seconds'] == 30
    assert payload['hits'][0]['text'] == payload['sources'][0]['result']['segments'][0]['text']
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_missing_empty_language_and_stale_pagination(page):
    identifier = prepare(page, count=2)
    base = page.url.rstrip('/') + f'/api/v1/captures/{identifier}'
    assert page.request.post(base + '/chunks/0/transcript', data={'language':'en'}).ok
    find(page, 101)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未转录 1 段')
    assert page.request.post(base + '/chunks/1/transcript', data={'language':'en'}).ok
    page.locator('#classroom-search-next').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('旧分页已停止')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    find(page, 202)
    page.locator('#classroom-language').select_option('zh')
    find(page, 0)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未转录 2 段')


def test_empty_audio_is_distinct_from_missing(page):
    prepare(page, count=1, silence=True); generate(page, 1)
    find(page, 0)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('空识别 1 段')
    playwright.expect(page.locator('#classroom-search-next')).to_be_disabled()


def test_cancel_late_response_releases_controls_without_publishing(page):
    prepare(page, count=1); generate(page, 1)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).endsWith('/transcripts/search')) {
          window.searchReady = true;
          await new Promise(resolve => {window.releaseSearch = resolve;});
        }
        return response;
      };
    }''')
    page.locator('#classroom-search-submit').click()
    page.wait_for_function('() => window.searchReady')
    for selector in ['#classroom-delete', '#classroom-language', '#classroom-extract', '#classroom-search-query']:
        playwright.expect(page.locator(selector)).to_be_disabled()
    page.locator('#classroom-search-cancel').click(); page.evaluate('() => window.releaseSearch()')
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('已取消')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()


@pytest.mark.parametrize('field', ['text', 'start_seconds', 'snapshot_sha256'])
def test_forged_projection_never_shown_or_exported(page, field):
    identifier = prepare(page, count=1); generate(page, 1)

    def forged(route):
        response = route.fetch(); value = response.json()
        if field == 'snapshot_sha256':
            value[field] = 'f' * 64
        else:
            value['hits'][0][field] = 'invented' if field == 'text' else 10
        headers = {key: value for key, value in response.headers.items()
                   if key.lower() != 'content-length'}
        route.fulfill(response=response, headers=headers, json=value)

    page.route(f'**/captures/{identifier}/transcripts/search', forged)
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()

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


def chinese_find(page, count):
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text(f'匹配 {count} 段译文', timeout=15000)
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()


def test_chinese_search_pagination_bilingual_source_range_audio_export_and_mobile(page):
    from test_classroom_translations_browser import translate, translated_calls
    identifier = prepare(page, count=6, translation=True); generate(page, 6); translate(page, 6)
    before = len(translated_calls(page))
    page.locator('#classroom-search-mode').select_option('translation')
    page.locator('#classroom-search-limit').select_option('5')
    page.locator('#classroom-search-query').fill('测试中文译文')
    chinese_find(page, 6)
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(5)
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('原始转录： original')
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('尚无句级时间对齐')
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('请核查数字')
    assert page.evaluate('window.injected') is None
    page.locator('#classroom-search-next').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('第 2 页')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(1)
    page.locator('#classroom-search-range').check()
    page.locator('#classroom-search-start').fill('30')
    page.locator('#classroom-search-end').fill('30.1')
    chinese_find(page, 1)
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('音频段跨越选择范围')
    page.locator('#classroom-search-results button').click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-1.wav')
    with page.expect_download() as download:
        page.locator('#classroom-search-download').click()
    value = json.loads(Path(download.value.path()).read_text())
    assert value['kind'] == 'classroom_translation_search' and value['alignment'] == 'whole-audio-chunk-v1'
    assert value['hits'][0]['sequence'] == 1 and value['hits'][0]['end_seconds'] == 60
    assert value['hits'][0]['text'] == value['translations'][0]['result']['translated_text']
    assert value['sources'][0]['result']['raw_text'] == value['translations'][0]['result']['source_text']
    assert len(translated_calls(page)) == before
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_chinese_missing_pending_and_changed_snapshot_stop_old_pagination(page):
    identifier = prepare(page, count=7, translation=True); generate(page, 7)
    base = page.url.rstrip('/') + f'/api/v1/captures/{identifier}'

    def saved(sequence):
        raw = page.request.get(base + f'/chunks/{sequence}/transcript').json()
        assert page.request.post(base + f'/chunks/{sequence}/translation', data={
            'language': 'en', 'source_transcript_sha256': raw['result_sha256']}).ok
    for sequence in range(6):
        saved(sequence)
    page.locator('#classroom-search-mode').select_option('translation')
    page.locator('#classroom-search-limit').select_option('5')
    chinese_find(page, 6)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未保存译文 1 段')
    saved(6)
    page.locator('#classroom-search-next').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('旧分页已停止')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    chinese_find(page, 7)
    page.locator('#classroom-language').select_option('auto')
    chinese_find(page, 0)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未转录 7 段')


def test_switch_search_scope_clears_results_and_restore_works_without_model(page):
    from test_classroom_transcripts_browser import reopen
    from test_classroom_translations_browser import translate, translated_calls
    identifier = prepare(page, count=1, translation=True); generate(page, 1); translate(page, 1)
    before = len(translated_calls(page))
    page.locator('#classroom-search-mode').select_option('translation'); chinese_find(page, 1)
    page.locator('#classroom-search-mode').select_option('original')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()
    page.locator('#classroom-search-query').fill('original'); find(page, 101)
    page.unroute('**/ui/config'); page.reload(); reopen(page, identifier)
    page.locator('#classroom-search-mode').select_option('translation'); chinese_find(page, 1)
    assert len(translated_calls(page)) == before


def test_cancelled_chinese_search_late_response_does_not_publish(page):
    from test_classroom_translations_browser import translate
    prepare(page, count=1, translation=True); generate(page, 1); translate(page, 1)
    page.locator('#classroom-search-mode').select_option('translation')
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).endsWith('/translations/search')) {
          window.chineseSearchReady = true;
          await new Promise(resolve => {window.releaseChineseSearch = resolve;});
        }
        return response;
      };
    }''')
    page.locator('#classroom-search-submit').click(); page.wait_for_function('() => window.chineseSearchReady')
    for selector in ['#classroom-search-mode', '#classroom-language', '#classroom-delete']:
        playwright.expect(page.locator(selector)).to_be_disabled()
    page.locator('#classroom-search-cancel').click(); page.evaluate('() => window.releaseChineseSearch()')
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('已取消')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-mode')).to_be_enabled()
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()


@pytest.mark.parametrize('field', ['text', 'source', 'start_seconds', 'requires_numeric_review'])
def test_forged_chinese_projection_and_sources_never_shown_or_exported(page, field):
    from test_classroom_translations_browser import translate
    identifier = prepare(page, count=1, translation=True); generate(page, 1); translate(page, 1)

    def forged(route):
        response = route.fetch(); value = response.json()
        if field == 'source':
            value['translations'][0]['source_transcript_sha256'] = 'f' * 64
        else:
            value['hits'][0][field] = {'text': '<script>window.injected=1</script>',
                'start_seconds': 10, 'requires_numeric_review': False}[field]
        headers = {key: value for key, value in response.headers.items() if key.lower() != 'content-length'}
        route.fulfill(response=response, headers=headers, json=value)
    page.route(f'**/captures/{identifier}/translations/search', forged)
    page.locator('#classroom-search-mode').select_option('translation')
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()
    assert page.evaluate('window.injected') is None


def overview_find(page, count):
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text(f'已选 {count} 条原句', timeout=15000)
    playwright.expect(page.locator('#classroom-search-submit')).to_be_enabled()


def test_whole_class_overview_source_audio_download_range_and_mobile(page):
    identifier = prepare(page, count=2); generate(page, 2)
    page.locator('#classroom-search-mode').select_option('overview')
    page.locator('#classroom-overview-count').select_option('6')
    overview_find(page, 6)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('可选 202 条')
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('未入选 196 条')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(6)
    playwright.expect(page.locator('#classroom-search-next')).to_be_disabled()
    playwright.expect(page.locator('#classroom-search-query')).to_be_disabled()
    assert page.evaluate('window.injected') is None
    page.locator('#classroom-search-results button').first.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-0.wav')
    with page.expect_download() as download:
        page.locator('#classroom-search-download').click()
    value = json.loads(Path(download.value.path()).read_text())
    assert value['kind'] == 'classroom_extractive_overview' and value['omitted_segment_count'] == 196
    for hit in value['hits']:
        source = next(s for s in value['sources'] if s['sequence'] == hit['sequence'])
        assert hit['text'] == source['result']['segments'][hit['segment_index']]['text']
    page.locator('#classroom-search-range').check()
    page.locator('#classroom-search-start').fill('30'); page.locator('#classroom-search-end').fill('30.1')
    overview_find(page, 1)
    playwright.expect(page.locator('#classroom-search-results')).to_contain_text('原句跨越选择范围')
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_overview_missing_empty_language_and_restore_without_model(page):
    from test_classroom_transcripts_browser import reopen
    identifier = prepare(page, count=2)
    base = page.url.rstrip('/') + f'/api/v1/captures/{identifier}'
    assert page.request.post(base + '/chunks/0/transcript', data={'language':'en'}).ok
    page.locator('#classroom-search-mode').select_option('overview'); overview_find(page, 12)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未转录 1 段')
    page.unroute('**/ui/config'); page.reload(); reopen(page, identifier)
    page.locator('#classroom-search-mode').select_option('overview'); overview_find(page, 12)
    page.locator('#classroom-language').select_option('zh'); overview_find(page, 0)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('尚未转录 2 段')
    prepare(page, count=1, silence=True); generate(page, 1)
    page.locator('#classroom-search-mode').select_option('overview'); overview_find(page, 0)
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('空识别 1 段')


def test_cancel_overview_late_response_and_scope_switch_release_controls(page):
    prepare(page, count=1); generate(page, 1)
    page.locator('#classroom-search-mode').select_option('overview')
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).endsWith('/overview')) {
          window.overviewReady = true;
          await new Promise(resolve => {window.releaseOverview = resolve;});
        }
        return response;
      };
    }''')
    page.locator('#classroom-search-submit').click(); page.wait_for_function('() => window.overviewReady')
    playwright.expect(page.locator('#classroom-search-mode')).to_be_disabled()
    page.locator('#classroom-search-cancel').click(); page.evaluate('() => window.releaseOverview()')
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('已取消')
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()
    page.locator('#classroom-search-mode').select_option('original')
    playwright.expect(page.locator('#classroom-search-query')).to_be_enabled()
    find(page, 101)


@pytest.mark.parametrize('field', ['text', 'start_seconds', 'omitted_segment_count'])
def test_forged_overview_is_never_displayed_or_exported(page, field):
    identifier = prepare(page, count=1); generate(page, 1)

    def forged(route):
        response = route.fetch(); value = response.json()
        if field == 'omitted_segment_count':
            value[field] += 1
        else:
            value['hits'][0][field] = 'invented' if field == 'text' else 10
        headers = {key: value for key, value in response.headers.items() if key.lower() != 'content-length'}
        route.fulfill(response=response, headers=headers, json=value)
    page.route(f'**/captures/{identifier}/overview', forged)
    page.locator('#classroom-search-mode').select_option('overview')
    page.locator('#classroom-search-submit').click()
    playwright.expect(page.locator('#classroom-search-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-search-results .transcript-segment')).to_have_count(0)
    playwright.expect(page.locator('#classroom-search-download')).to_be_disabled()

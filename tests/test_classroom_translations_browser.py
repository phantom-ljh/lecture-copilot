"""Synthetic source-grounded persistence tests, not an actual translation quality benchmark."""
import json
from pathlib import Path

from test_classroom_transcripts_browser import generate, prepare, reopen
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def translated_calls(page):
    return page.request.get(page.url.rstrip('/') + '/test-translation-calls').json()


def translate(page, count):
    playwright.expect(page.locator('#classroom-translate')).to_be_enabled()
    page.locator('#classroom-translate').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text(f'已有译文 {count} 段', timeout=15000)
    playwright.expect(page.locator('#classroom-translation-refresh')).to_be_enabled()


def test_queue_save_restore_source_pair_and_bilingual_export(page):
    identifier = prepare(page, count=2, translation=True)
    generate(page, 2)
    before = len(translated_calls(page)); translate(page, 2)
    assert len(translated_calls(page)) == before + 2
    page.locator('#classroom-translation-open').click()
    playwright.expect(page.locator('#classroom-bilingual-target')).to_contain_text('测试中文译文')
    playwright.expect(page.locator('#classroom-bilingual-source')).to_contain_text('<script>')
    assert page.evaluate('window.injected') is None
    playwright.expect(page.locator('#classroom-bilingual-review')).to_contain_text('核查数字')
    with page.expect_download() as download:
        page.locator('#classroom-bilingual-chunk-json').click()
    chunk = json.loads(Path(download.value.path()).read_text())
    assert chunk['kind'] == 'classroom_bilingual_chunk'
    assert chunk['transcript']['result']['raw_text'] == chunk['translation']['result']['source_text']
    for format in ['json', 'txt']:
        with page.expect_download() as download:
            page.locator('#classroom-bilingual-' + format).click()
        data = Path(download.value.path()).read_text()
        if format == 'json':
            payload = json.loads(data)
            assert payload['counts']['completed'] == 2
            assert payload['entries'][0]['translation']['result']['source_text'] == payload['entries'][0]['transcript']['result']['raw_text']
            assert payload['entries'][0]['translation']['result']['engine_version'] == 'synthetic-browser-fixture'
        else:
            assert 'original <script>' in data and '测试中文译文' in data
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('已有译文 2 段')
    playwright.expect(page.locator('#classroom-translate')).to_be_disabled()
    page.locator('#classroom-translation-open').click()
    playwright.expect(page.locator('#classroom-bilingual-target')).to_be_visible()
    assert len(translated_calls(page)) == before + 2


def test_failure_and_retry_skip_persisted_translation_prefix(page):
    identifier = prepare(page, count=3, translation=True); generate(page, 3)
    before = len(translated_calls(page))
    page.route(f'**/captures/{identifier}/chunks/1/translation', lambda route: route.fulfill(status=502, json={'detail':'fixture'})
               if route.request.method == 'POST' else route.continue_())
    page.locator('#classroom-translate').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('处理已停止')
    assert len(translated_calls(page)) == before + 1
    page.unroute(f'**/captures/{identifier}/chunks/1/translation')
    page.locator('#classroom-translation-refresh').click()
    translate(page, 3)
    assert len(translated_calls(page)) == before + 3


def test_cancelled_late_reply_commits_current_translation_but_stops_later_work(page):
    prepare(page, count=2, translation=True); generate(page, 2)
    before = len(translated_calls(page))
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).includes('/chunks/0/translation')) {
          window.translationReady = true;
          await new Promise(resolve => { window.releaseTranslation = resolve; });
        }
        return response;
      };
    }''')
    page.locator('#classroom-translate').click()
    page.wait_for_function('() => window.translationReady')
    playwright.expect(page.locator('#classroom-transcribe')).to_be_disabled()
    playwright.expect(page.locator('#classroom-delete')).to_be_disabled()
    playwright.expect(page.locator('#classroom-language')).to_be_disabled()
    page.locator('#classroom-translation-cancel').click()
    page.evaluate('() => { window.releaseTranslation(); }')
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('已停止等待')
    assert len(translated_calls(page)) == before + 1
    page.locator('#classroom-translation-refresh').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('已有译文 1 段')
    translate(page, 2)
    assert len(translated_calls(page)) == before + 2


def test_empty_nonenglish_missing_and_language_collections_remain_explicit(page):
    before = len(translated_calls(page))
    prepare(page, count=1, silence=True, translation=True); generate(page, 1)
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('原始识别为空 1 段')
    playwright.expect(page.locator('#classroom-translate')).to_be_disabled()
    with page.expect_download() as download:
        page.locator('#classroom-bilingual-json').click()
    assert json.loads(Path(download.value.path()).read_text())['entries'][0]['state'] == 'empty'
    prepare(page, count=1, translation=True)
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('尚未转录 1 段')
    page.locator('#classroom-language').select_option('zh'); generate(page, 1)
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('仅支持英语译中文 1 段')
    playwright.expect(page.locator('#classroom-translate')).to_be_disabled()
    assert len(translated_calls(page)) == before
    page.locator('#classroom-language').select_option('auto'); generate(page, 1); translate(page, 1)
    page.locator('#classroom-language').select_option('en')
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('尚未转录 1 段')


def test_corrupt_translation_receipt_cannot_replace_raw_text_and_can_recover(page):
    identifier = prepare(page, count=1, translation=True); generate(page, 1)
    def wrong(route):
        response = route.fetch(); value = response.json()
        value['source_transcript_sha256'] = 'f' * 64
        route.fulfill(response=response, json=value)
    page.route(f'**/captures/{identifier}/chunks/0/translation', wrong)
    page.locator('#classroom-translate').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('处理已停止')
    playwright.expect(page.locator('#classroom-translation-output')).to_be_hidden()
    page.unroute(f'**/captures/{identifier}/chunks/0/translation')
    page.locator('#classroom-translation-refresh').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('已有译文 1 段')
    page.locator('#classroom-translation-open').click()
    playwright.expect(page.locator('#classroom-bilingual-source')).to_contain_text('original')
    playwright.expect(page.locator('#classroom-bilingual-target')).to_contain_text('测试中文译文')


def test_bilingual_export_bad_source_is_rejected_without_download(page):
    identifier = prepare(page, count=1, translation=True); generate(page, 1); translate(page, 1)
    downloads = []; page.on('download', lambda item: downloads.append(item))
    def wrong(route):
        response = route.fetch(); value = response.json()
        value['entries'][0]['translation']['source_transcript_sha256'] = 'f' * 64
        headers = dict(response.headers); headers.pop('content-length', None)
        route.fulfill(status=response.status, headers=headers, json=value)
    page.route(f'**/captures/{identifier}/translations/export?*', wrong)
    page.locator('#classroom-bilingual-json').click()
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('校验失败')
    assert downloads == []


def test_cancelled_export_and_deleted_capture_release_busy_state(page):
    identifier = prepare(page, count=1, translation=True); generate(page, 1); translate(page, 1)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/translations/export?')) await new Promise(resolve => { window.releaseExport = resolve; });
        return response;
      };
    }''')
    downloads = []; page.on('download', lambda item: downloads.append(item))
    page.locator('#classroom-bilingual-json').click(); page.wait_for_function('() => !!window.releaseExport')
    page.locator('#classroom-translation-cancel').click(); page.evaluate('() => { window.releaseExport(); }')
    playwright.expect(page.locator('#classroom-translation-status')).to_contain_text('取消')
    assert downloads == []
    page.on('dialog', lambda dialog: dialog.accept()); page.locator('#classroom-delete').click()
    playwright.expect(page.locator('#classroom-translation-panel')).to_be_hidden()
    assert page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/0/translation').status == 404


def test_mobile_bilingual_output_and_restore_without_model(page):
    identifier = prepare(page, count=1, state='interrupted', translation=True); generate(page, 1); translate(page, 1)
    page.set_viewport_size({'width':360, 'height':800})
    page.locator('#classroom-translation-open').click()
    playwright.expect(page.locator('#classroom-bilingual-target')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.unroute('**/ui/config')
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-translate')).to_be_disabled()
    page.locator('#classroom-translation-open').click()
    playwright.expect(page.locator('#classroom-bilingual-target')).to_contain_text('测试中文译文')

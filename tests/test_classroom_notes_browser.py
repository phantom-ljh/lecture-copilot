"""Real excerpt persistence and browser lifecycle with synthetic ASR input."""
import json
from pathlib import Path

import pytest

from test_classroom_transcripts_browser import calls, generate, prepare, reopen
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def extract(page, count):
    playwright.expect(page.locator('#classroom-extract')).to_be_enabled()
    page.locator('#classroom-extract').click()
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text(f'已有摘录 {count} 段', timeout=15000)
    playwright.expect(page.locator('#classroom-notes-refresh')).to_be_enabled()


def test_generate_reopen_seek_export_and_mobile_without_translation_model(page):
    identifier = prepare(page, count=2)
    generate(page, 2); extract(page, 2)
    page.locator('#classroom-notes-chunk').select_option('1')
    page.locator('#classroom-notes-open').click()
    playwright.expect(page.locator('#classroom-excerpts-list .transcript-segment')).to_have_count(6)
    playwright.expect(page.locator('#classroom-excerpts-info')).to_contain_text('未入选 95 条')
    playwright.expect(page.locator('#classroom-excerpts-list')).to_contain_text('<script>')
    assert page.evaluate('window.injected') is None
    playwright.expect(page.locator('#classroom-excerpts-list button').first).to_contain_text('课堂 30.00')
    page.locator('#classroom-excerpts-list button').first.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-1.wav')
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    for kind in ['chunk-json', 'json', 'txt']:
        with page.expect_download() as download:
            page.locator('#classroom-excerpts-' + kind).click()
        data = Path(download.value.path()).read_text()
        if kind == 'json':
            payload = json.loads(data)
            assert payload['counts'] == {'missing_transcript': 0, 'pending': 0, 'completed': 2}
            assert payload['entries'][1]['classroom_highlights'][0]['start_seconds'] == 30
        elif kind == 'chunk-json':
            payload = json.loads(data)
            assert payload['notes']['sequence'] == 1
            assert payload['notes']['source_transcript_sha256'] == payload['transcript']['result_sha256']
        else:
            assert '未入选：95' in data and '原句索引' in data
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('已有摘录 2 段')
    playwright.expect(page.locator('#classroom-extract')).to_be_disabled()
    page.locator('#classroom-notes-open').click()
    playwright.expect(page.locator('#classroom-notes-output')).to_be_visible()
    assert len(calls(page, identifier)) == 2


def test_failure_resumes_only_pending_chunks(page):
    identifier = prepare(page, count=3); generate(page, 3)
    posted = []
    page.on('request', lambda request: posted.append(request.url) if request.method == 'POST' and request.url.endswith('/notes') else None)
    pattern = f'**/captures/{identifier}/chunks/1/notes'
    page.route(pattern, lambda route: route.fulfill(status=502, json={'detail': 'synthetic failure'}))
    page.locator('#classroom-extract').click()
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('处理已停止')
    page.unroute(pattern); extract(page, 3)
    assert sum('/chunks/0/notes' in url for url in posted) == 1
    assert sum('/chunks/1/notes' in url for url in posted) == 2
    assert sum('/chunks/2/notes' in url for url in posted) == 1


def test_cancel_late_reply_preserves_prefix_and_blocks_other_mutations(page):
    prepare(page, count=2); generate(page, 2)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).endsWith('/chunks/0/notes')) {
          window.notesReady = true;
          await new Promise(resolve => { window.releaseNotes = resolve; });
        }
        return response;
      };
    }''')
    page.locator('#classroom-extract').click(); page.wait_for_function('() => window.notesReady')
    for selector in ['#classroom-transcribe', '#classroom-translate', '#classroom-delete', '#classroom-language']:
        playwright.expect(page.locator(selector)).to_be_disabled()
    page.locator('#classroom-notes-cancel').click(); page.evaluate('() => window.releaseNotes()')
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('已停止等待')
    page.locator('#classroom-notes-refresh').click()
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('已有摘录 1 段')
    extract(page, 2)


def test_missing_empty_and_language_collections(page):
    identifier = prepare(page, count=1, silence=True)
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('尚未转录 1 段')
    with page.expect_download() as download:
        page.locator('#classroom-excerpts-json').click()
    assert json.loads(Path(download.value.path()).read_text())['entries'][0]['state'] == 'missing_transcript'
    generate(page, 1); extract(page, 1)
    page.locator('#classroom-notes-open').click()
    playwright.expect(page.locator('#classroom-excerpts-warning')).to_contain_text('没有可摘录原句')
    page.locator('#classroom-language').select_option('zh')
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('尚未转录 1 段')
    generate(page, 1); extract(page, 1)
    page.locator('#classroom-language').select_option('en')
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('已有摘录 1 段')
    assert len(calls(page, identifier)) == 2


@pytest.mark.parametrize('field', ['text', 'request_id', 'start_seconds'])
def test_corrupt_source_or_excerpt_is_rejected(page, field):
    identifier = prepare(page, count=1); generate(page, 1); extract(page, 1)
    pattern = f'**/captures/{identifier}/chunks/0/notes?*'

    def wrong(route):
        response = route.fetch(); value = response.json()
        if field == 'request_id':
            value['result'][field] = '00000000-0000-5000-8000-000000000000'
        else:
            value['result']['highlights'][0][field] = 'invented statement' if field == 'text' else 9
        route.fulfill(response=response, json=value)

    page.route(pattern, wrong)
    page.locator('#classroom-notes-open').click()
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-notes-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-notes-open')).to_be_enabled()
    page.unroute(pattern)
    page.locator('#classroom-notes-open').click()
    playwright.expect(page.locator('#classroom-notes-output')).to_be_visible()


def test_export_rejects_forged_global_time_and_cancelled_download(page):
    identifier = prepare(page, count=1); generate(page, 1); extract(page, 1)
    downloads = []; page.on('download', lambda item: downloads.append(item))
    pattern = f'**/captures/{identifier}/notes/export?*'
    def wrong(route):
        response = route.fetch(); value = response.json()
        value['entries'][0]['classroom_highlights'][0]['start_seconds'] = 999
        headers = dict(response.headers); headers.pop('content-length', None)
        route.fulfill(status=response.status, headers=headers, json=value)
    page.route(pattern, wrong)
    page.locator('#classroom-excerpts-json').click()
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('课堂时间校验失败')
    assert not downloads
    page.unroute(pattern)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/notes/export?')) await new Promise(resolve => { window.releaseExport = resolve; });
        return response;
      };
    }''')
    page.locator('#classroom-excerpts-json').click(); page.wait_for_function('() => !!window.releaseExport')
    page.locator('#classroom-notes-cancel').click(); page.evaluate('() => window.releaseExport()')
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('取消')
    assert not downloads


def test_old_read_cannot_survive_language_switch_or_deleted_capture(page):
    identifier = prepare(page, count=1); generate(page, 1); extract(page, 1)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/chunks/0/notes?')) await new Promise(resolve => { window.releaseRead = resolve; });
        return response;
      };
    }''')
    page.locator('#classroom-notes-open').click(); page.wait_for_function('() => !!window.releaseRead')
    page.evaluate('''() => {
      const input = document.getElementById('classroom-language'); input.value = 'zh';
      input.dispatchEvent(new Event('change')); window.releaseRead();
    }''')
    playwright.expect(page.locator('#classroom-notes-status')).to_contain_text('尚未转录 1 段')
    playwright.expect(page.locator('#classroom-notes-output')).to_be_hidden()
    page.on('dialog', lambda dialog: dialog.accept()); page.locator('#classroom-delete').click()
    playwright.expect(page.locator('#classroom-notes-panel')).to_be_hidden()
    assert page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/notes').status == 404

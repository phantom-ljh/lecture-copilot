"""Opt-in live processing with synthetic providers and real capture persistence."""
import pytest
from test_classroom_browser import inject, reopen, start
from test_classroom_summaries_browser import calls, configure
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

server = synthetic_server
page = browser_page


def begin(page, enabled=True, *, translate=False, summarize=True, overlap=False):
    configure(page, translation=translate, summary=summarize)
    playwright.expect(page.locator('#classroom-live-enabled')).to_be_enabled()
    if enabled:
        page.locator('#classroom-live-enabled').check()
    if summarize:
        page.locator('#classroom-live-summarize').check()
    if translate:
        page.locator('#classroom-live-translate').check()
        page.locator('#classroom-live-overlap').set_checked(overlap)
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


def translation_calls(page):
    return page.request.get(page.url.rstrip('/') + '/test-translation-calls').json()


def translation_index(page, identifier):
    return page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/translations?language=en').json()


@pytest.mark.parametrize('overlap', [False, True])
def test_pending_summary_allows_new_bilingual_audio_and_does_not_duplicate(page, overlap):
    identifier = begin(page, translate=True, overlap=overlap)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).endsWith('/summaries/3')) {
          window.summaryWaiting = true;
          await new Promise(resolve => { window.releaseLiveSummary = resolve; });
        }
        return response;
      };
    }''')
    for count in range(1, 5):
        append(page, count)
    page.wait_for_function('() => window.summaryWaiting')
    try:
        for count in range(5, 9):
            append(page, count)
        playwright.expect(page.locator('#classroom-live-status')).to_contain_text(
            '已有 8 段译文', timeout=15000)
        assert [c['end_sequence'] for c in calls(page, identifier)] == [3]
        playwright.expect(page.locator('#classroom-live-output')).to_be_hidden()
        assert page.evaluate('window.testCapture.phase') == 'recording'
    finally:
        page.evaluate('() => window.releaseLiveSummary()')
    playwright.expect(page.locator('#classroom-live-info')).to_contain_text(
        '120.00–240.00', timeout=15000)
    assert [c['end_sequence'] for c in calls(page, identifier)] == [3, 7]
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text(
        '自动处理结束', timeout=20000)
    completed_calls = calls(page, identifier)
    page.reload()
    reopen(page, identifier)
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text(
        '自动处理结束', timeout=20000)
    assert calls(page, identifier) == completed_calls


def test_live_bilingual_summary_closed_tail_export_and_no_duplicate_after_reload(page):
    before = len(translation_calls(page))
    identifier = begin(page, translate=True)
    for count in range(1, 5):
        append(page, count)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 4 段译文', timeout=20000)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible()
    assert page.evaluate('window.testCapture.phase') == 'recording'
    playwright.expect(page.locator('#classroom-live-translation-text')).to_contain_text('测试中文译文')
    playwright.expect(page.locator('#classroom-live-translation-source')).to_contain_text('<script>')
    playwright.expect(page.locator('#classroom-live-translation-review')).to_contain_text('数字存在差异')
    playwright.expect(page.locator('#classroom-live-translate')).to_be_disabled()
    assert page.evaluate('window.injected') is None
    page.set_viewport_size({'width': 360, 'height': 800})
    page.locator('#classroom-live-bilingual summary').click()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert page.locator('#classroom-live-translation-source').evaluate(
        "node => getComputedStyle(node).whiteSpace === 'pre-wrap' && node.clientHeight <= 24 * parseFloat(getComputedStyle(document.documentElement).fontSize)")
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    index = translation_index(page, identifier)
    assert all(e['state'] in ('completed', 'empty') for e in index['entries'])
    completed = sum(e['state'] == 'completed' for e in index['entries'])
    assert len(translation_calls(page)) - before == completed
    export = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/translations/export?language=en&format=json').json()
    assert export['capture']['live_plan']['translate_chinese']
    for entry in export['entries']:
        if entry['state'] == 'completed':
            assert entry['translation']['result']['source_text'] == entry['transcript']['result']['raw_text']
            assert entry['translation']['source_transcript_sha256'] == entry['transcript']['result_sha256']
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_hidden()
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_visible()
    assert len(translation_calls(page)) - before == completed
    configure(page); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-live-resume')).to_be_disabled()
    assert translation_index(page, identifier) == index


def test_live_translation_failure_keeps_recording_and_retry_keeps_raw_prefix(page):
    identifier = begin(page, translate=True)
    pattern = f'**/captures/{identifier}/chunks/0/translation'
    page.route(pattern, lambda route: route.fulfill(status=502, json={'detail': 'synthetic failure'})
               if route.request.method == 'POST' else route.continue_())
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('翻译请求失败')
    append(page, 2)
    assert page.evaluate('window.testCapture.phase') == 'recording'
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段文字', timeout=20000)
    assert [e['state'] for e in translation_index(page, identifier)['entries']] == ['pending', 'pending']
    page.unroute(pattern); page.locator('#classroom-live-retry').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段译文', timeout=20000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    native_calls = page.request.get(page.url.rstrip('/') + '/test-asr-calls').json()
    assert sum(c['filename'] == f'classroom-{identifier}-000.wav' for c in native_calls) == 1


def test_cancelled_late_translation_is_saved_without_next_job_and_resume_reuses_it(page):
    before = len(translation_calls(page))
    identifier = begin(page, translate=True)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).endsWith('/chunks/0/translation')) {
          window.translationReady = true;
          await new Promise(resolve => { window.releaseTranslation = resolve; });
        }
        return response;
      };
    }''')
    append(page, 1); page.wait_for_function('() => window.translationReady')
    page.locator('#classroom-live-cancel').click(); page.evaluate('() => window.releaseTranslation()')
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_hidden()
    append(page, 2); stop(page)
    assert [e['state'] for e in translation_index(page, identifier)['entries'][:2]] == ['completed', 'missing_transcript']
    assert len(translation_calls(page)) - before == 1
    page.reload(); reopen(page, identifier)
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    completed = sum(e['state'] == 'completed' for e in translation_index(page, identifier)['entries'])
    assert len(translation_calls(page)) - before == completed
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_visible()


def test_live_translation_default_off_and_chinese_language_clears_opt_in(page):
    configure(page, translation=True)
    playwright.expect(page.locator('#classroom-live-translate')).to_be_enabled()
    assert not page.locator('#classroom-live-translate').is_checked()
    page.locator('#classroom-live-translate').check()
    page.locator('#classroom-live-language').select_option('zh')
    assert not page.locator('#classroom-live-translate').is_checked()
    playwright.expect(page.locator('#classroom-live-translate')).to_be_disabled()
    page.locator('#classroom-live-language').select_option('en')
    page.locator('#classroom-live-enabled').check()
    before = len(translation_calls(page)); start(page)
    identifier = page.evaluate('window.testCapture.id'); append(page, 1); stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    assert len(translation_calls(page)) == before
    assert translation_index(page, identifier)['entries'][0]['state'] == 'pending'


def test_asr_only_shows_saved_raw_without_other_models_and_keeps_closed_manual_summary(page):
    identifier = begin(page, summarize=False)
    for count in range(1, 5): append(page, count)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 4 段', timeout=20000)
    native = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/3/transcript?language=en').json()
    playwright.expect(page.locator('#classroom-live-raw-text')).to_have_text(native['result']['raw_text'])
    assert page.evaluate('window.injected') is None
    assert page.evaluate('window.testCapture.phase') == 'recording'
    assert calls(page, identifier) == []
    assert page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/summaries?language=en').json()['entries'] == []
    playwright.expect(page.locator('#classroom-live-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_hidden()
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    assert calls(page, identifier) == []
    configure(page); reopen(page, identifier)
    page.locator('#classroom-summarize').click()
    playwright.expect(page.locator('#classroom-summary-status')).to_contain_text('已有摘要', timeout=20000)
    assert calls(page, identifier)
    configure(page, asr=False, summary=False); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-live-enabled')).to_be_disabled()
    playwright.expect(page.locator('#classroom-live-resume')).to_be_disabled()
    assert page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/3/transcript?language=en').json() == native


def test_translation_without_summary_model_restores_only_saved_options(page):
    identifier = begin(page, translate=True, summarize=False)
    for count in range(1, 3): append(page, count)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段译文', timeout=20000)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 2 段')
    playwright.expect(page.locator('#classroom-live-bilingual')).to_be_visible()
    assert calls(page, identifier) == []
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    before = len(translation_calls(page))
    # Options for a new recording do not override an opened capture's immutable plan.
    configure(page, translation=True); reopen(page, identifier)
    assert not page.locator('#classroom-live-summarize').is_checked()
    page.locator('#classroom-live-summarize').check()
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    playwright.expect(page.locator('#classroom-live-raw')).to_be_visible()
    assert calls(page, identifier) == [] and len(translation_calls(page)) == before
    configure(page, translation=True, summary=False); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-live-resume')).to_be_enabled()


def test_asr_only_late_cancel_restores_raw_before_next_failed_request(page):
    identifier = begin(page, summarize=False)
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (args[1]?.method === 'POST' && String(args[0]).endsWith('/chunks/0/transcript')) {
          window.rawReady = true; await new Promise(resolve => { window.releaseRaw = resolve; });
        }
        return response;
      };
    }''')
    append(page, 1); page.wait_for_function('() => window.rawReady')
    page.locator('#classroom-live-cancel').click(); page.evaluate('() => window.releaseRaw()')
    playwright.expect(page.locator('#classroom-live-raw')).to_be_hidden()
    append(page, 2); stop(page)
    page.reload(); reopen(page, identifier)
    pattern = f'**/captures/{identifier}/chunks/1/transcript'
    page.route(pattern, lambda route: route.fulfill(status=502, json={'detail': 'synthetic failure'})
               if route.request.method == 'POST' else route.continue_())
    page.locator('#classroom-live-resume').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理已暂停')
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段')
    native = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/0/transcript?language=en').json()
    playwright.expect(page.locator('#classroom-live-raw-text')).to_have_text(native['result']['raw_text'])
    page.unroute(pattern); page.locator('#classroom-live-retry').click()
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    native_calls = page.request.get(page.url.rstrip('/') + '/test-asr-calls').json()
    assert sum(c['filename'] == f'classroom-{identifier}-000.wav' for c in native_calls) == 1
    assert calls(page, identifier) == []


def test_summary_service_failure_keeps_asr_and_translation_running(page):
    identifier = begin(page, translate=True)
    pattern = f'**/captures/{identifier}/summaries/3'
    page.route(pattern, lambda route: route.fulfill(status=503, json={'detail': 'synthetic unavailable'})
               if route.request.method == 'POST' else route.continue_())
    for count in range(1, 6):
        append(page, count)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('摘要已暂停', timeout=20000)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 5 段文字', timeout=20000)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 5 段译文', timeout=20000)
    assert page.evaluate('window.testCapture.phase') == 'recording'
    playwright.expect(page.locator('#classroom-live-retry')).to_be_visible()
    page.unroute(pattern)
    page.locator('#classroom-live-retry').click()
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    assert len(calls(page, identifier)) == 1
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)


def test_live_history_read_keeps_selected_raw_and_bilingual_while_recording(page):
    identifier = begin(page, translate=True, summarize=False)
    for count in range(1, 3): append(page, count)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段译文', timeout=20000)
    before = len(translation_calls(page))
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(2)
    page.locator('#classroom-review-entry').select_option('0')
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-output')).to_be_visible()
    playwright.expect(page.locator('#classroom-review-info')).to_contain_text('第 1 段')
    native = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/0/transcript?language=en').json()
    translated = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/0/translation?language=en').json()
    playwright.expect(page.locator('#classroom-review-content pre').nth(0)).to_have_text(native['result']['raw_text'])
    playwright.expect(page.locator('#classroom-review-content pre').nth(1)).to_have_text(translated['result']['translated_text'])
    assert len(translation_calls(page)) == before and page.evaluate('window.injected') is None
    assert page.evaluate('window.testCapture.phase') == 'recording'
    append(page, 3)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 3 段译文', timeout=20000)
    playwright.expect(page.locator('#classroom-review-info')).to_contain_text('第 1 段')
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(2)
    page.locator('#classroom-review-entry').select_option('1')
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(3)
    assert page.locator('#classroom-review-entry').input_value() == '1'
    page.locator('#classroom-review-next').click()
    playwright.expect(page.locator('#classroom-review-info')).to_contain_text('第 3 段')
    page.locator('#classroom-review-prev').click()
    playwright.expect(page.locator('#classroom-review-info')).to_contain_text('第 2 段')
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert page.locator('#classroom-review-content').evaluate('(el) => getComputedStyle(el).maxHeight !== "none"')
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)


def test_live_history_summary_quotes_restore_without_models_or_new_generation(page):
    identifier = begin(page, translate=True)
    for count in range(1, 5): append(page, count)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(1)
    before = len(calls(page, identifier))
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-content > article blockquote')).to_have_count(2)
    playwright.expect(page.locator('#classroom-review-content > details blockquote')).to_have_count(402)
    playwright.expect(page.locator('#classroom-review-content')).to_contain_text('测试中文归纳 <img')
    assert page.evaluate('window.injected') is None
    assert len(calls(page, identifier)) == before
    assert page.evaluate('window.testCapture.phase') == 'recording'
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    summary_before, translation_before = len(calls(page, identifier)), len(translation_calls(page))
    saved_windows = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/summaries?language=en').json()
    completed_windows = sum(entry['state'] == 'completed' for entry in saved_windows['entries'])
    configure(page, asr=False, summary=False, translation=False); reopen(page, identifier)
    playwright.expect(page.locator('#classroom-review')).to_be_visible()
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(completed_windows)
    page.locator('#classroom-review-entry').select_option('3')
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-content > article blockquote')).to_have_count(2)
    playwright.expect(page.locator('#classroom-review-content > details blockquote')).to_have_count(402)
    page.locator('#classroom-review-mode').select_option('text')
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-entry').select_option('0')
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-content pre')).to_have_count(2)
    assert len(calls(page, identifier)) == summary_before and len(translation_calls(page)) == translation_before
    playwright.expect(page.locator('#classroom-live-resume')).to_be_disabled()
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_live_history_rejects_wrong_receipt_then_recovers_and_new_capture_clears(page):
    identifier = begin(page, summarize=False)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    pattern = f'**/captures/{identifier}/chunks/0/transcript?language=en'
    def wrong_receipt(route):
        response = route.fetch(); value = response.json(); value['result_sha256'] = 'f' * 64
        route.fulfill(response=response, json=value)
    page.route(pattern, wrong_receipt)
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-status')).to_contain_text('回看原文回执不一致')
    playwright.expect(page.locator('#classroom-review-output')).to_be_hidden()
    assert page.evaluate('window.testCapture.phase') == 'recording'
    page.unroute(pattern); page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-output')).to_be_visible()
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    next_id = begin(page, summarize=False)
    assert next_id != identifier
    playwright.expect(page.locator('#classroom-review-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(0)
    stop(page)


def test_live_review_segment_pages_seek_saved_audio_after_stop_without_inference(page):
    from test_classroom_transcripts_browser import calls as asr_calls

    identifier = begin(page, summarize=False)
    for count in range(1, 3): append(page, count)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 2 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(2)
    page.locator('#classroom-review-entry').select_option('1')
    page.locator('#classroom-review-open').click()
    detail = page.locator('#classroom-review-content details')
    detail.locator('summary').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(50)
    playwright.expect(detail.get_by_text('第 1–50 条，共 101 条。', exact=True)).to_be_visible()
    playwright.expect(detail.get_by_role('button', name='回听此原句').first).to_be_disabled()
    detail.get_by_role('button', name='下一页原句').click()
    playwright.expect(detail.get_by_text('第 51–100 条，共 101 条。', exact=True)).to_be_visible()
    assert page.evaluate('window.injected') is None
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    before = len(asr_calls(page, identifier))
    button = detail.get_by_role('button', name='回听此原句').first
    playwright.expect(button).to_be_enabled()
    page.evaluate('''() => { window.reviewTargets = []; window.addEventListener('classroom-play-request',
        event => window.reviewTargets.push(event.detail)); }''')
    button.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-1.wav')
    expected = 50 * 30 / 101
    page.wait_for_function('s => Math.abs(document.getElementById("classroom-player").currentTime - s) < .05', arg=expected)
    target = page.evaluate('window.reviewTargets.at(-1)')
    assert target['capture_id'] == identifier and target['sequence'] == 1
    assert abs(target['seconds'] - expected) < 1e-8 and len(target['audio_sha256']) == 64
    detail.get_by_role('button', name='下一页原句').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(1)
    playwright.expect(detail.get_by_role('button', name='下一页原句')).to_be_disabled()
    detail.get_by_role('button', name='上一页原句').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(50)
    assert len(asr_calls(page, identifier)) == before
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_live_review_summary_citation_seeks_its_source_without_models(page):
    from test_classroom_transcripts_browser import calls as asr_calls

    identifier = begin(page)
    for count in range(1, 5): append(page, count)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    before = (len(asr_calls(page, identifier)), len(calls(page, identifier)))
    configure(page, asr=False, summary=False, translation=False); reopen(page, identifier)
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-entry').select_option('3')
    page.locator('#classroom-review-open').click()
    buttons = page.locator('#classroom-review-content').get_by_role('button', name='回听此原句')
    playwright.expect(buttons).to_have_count(2)
    buttons.last.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-3.wav')
    page.wait_for_function('s => Math.abs(document.getElementById("classroom-player").currentTime - s) < .05', arg=100 * 30 / 101)
    assert (len(asr_calls(page, identifier)), len(calls(page, identifier))) == before
    assert page.evaluate('window.injected') is None


def test_live_review_replay_rejects_corrupt_audio_and_stale_capture_targets(page):
    identifier = begin(page, summarize=False)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段', timeout=20000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-open').click()
    button = page.locator('#classroom-review-content').get_by_role('button', name='回听本段原音频')
    playwright.expect(button).to_be_enabled()
    page.evaluate('''() => { window.staleReviewPlay = document.querySelector('[data-review-play]');
        window.reviewTargets = []; window.addEventListener('classroom-play-request', e => window.reviewTargets.push(e.detail)); }''')
    audio_reads = []
    def corrupt(route):
        audio_reads.append(route.request.url)
        response = route.fetch(); data = bytearray(response.body()); data[-1] ^= 1
        route.fulfill(response=response, body=bytes(data))
    pattern = f'**/captures/{identifier}/chunks/0/audio'
    page.route(pattern, corrupt)
    page.evaluate('''id => window.dispatchEvent(new CustomEvent("classroom-play-request", {detail: {
        capture_id: id, sequence: 0, seconds: 0, audio_sha256: "f".repeat(64)}}))''', identifier)
    assert audio_reads == []
    button.click()
    playwright.expect(page.locator('#classroom-library-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-audio-output')).to_be_hidden()
    page.unroute(pattern); button.click()
    playwright.expect(page.locator('#classroom-audio-output')).to_be_visible()
    before = page.evaluate('window.reviewTargets.length')
    start(page)
    next_id = page.evaluate('window.testCapture.id')
    assert next_id != identifier
    page.evaluate('window.staleReviewPlay.click()')
    assert page.evaluate('window.reviewTargets.length') == before
    playwright.expect(page.locator('#classroom-audio-output')).to_be_hidden()
    stop(page)


def test_live_history_time_and_local_keyword_filters_keep_source_ids_and_frozen_scope(page):
    from test_classroom_transcripts_browser import calls as asr_calls

    identifier = begin(page, summarize=False)
    for count in range(1, 3): append(page, count)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 2 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(2)
    page.locator('#classroom-review-range').check()
    page.locator('#classroom-review-start').fill('35')
    page.locator('#classroom-review-end').fill('35.2')
    page.locator('#classroom-review-apply').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(1)
    assert page.locator('#classroom-review-entry').input_value() == '1'
    page.locator('#classroom-review-open').click()
    detail = page.locator('#classroom-review-content details')
    detail.locator('summary').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(2)
    playwright.expect(detail).to_contain_text('原句 1:16')
    playwright.expect(detail).to_contain_text('原句 1:17')
    query = detail.get_by_role('searchbox', name='本段原句关键词')
    query.fill('ORIGINAL')
    playwright.expect(detail.locator('blockquote')).to_have_count(0)
    detail.get_by_role('button', name='查找本段原句').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(2)
    query.fill('no such phrase')
    detail.get_by_role('button', name='查找本段原句').click()
    playwright.expect(detail).to_contain_text('没有匹配原句')
    query.fill('x' * 121)
    detail.get_by_role('button', name='查找本段原句').click()
    playwright.expect(detail).to_contain_text('最多 120 个字符')
    playwright.expect(detail.locator('blockquote')).to_have_count(0)
    detail.get_by_role('button', name='清除关键词').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(2)
    native = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/1/transcript?language=en').json()
    playwright.expect(page.locator('#classroom-review-content pre').first).to_have_text(native['result']['raw_text'])
    assert page.evaluate('window.injected') is None
    append(page, 3)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 3 段', timeout=20000)
    playwright.expect(detail.locator('blockquote')).to_have_count(2)
    playwright.expect(page.locator('#classroom-review-filter-status')).to_contain_text('0–60.00 秒')
    page.locator('#classroom-review-start').fill('0')
    page.locator('#classroom-review-end').fill('90')
    page.locator('#classroom-review-apply').click()
    playwright.expect(page.locator('#classroom-review-filter-status')).to_contain_text('有效课堂时间')
    playwright.expect(page.locator('#classroom-review-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(0)
    before = len(asr_calls(page, identifier))
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(3)
    assert len(asr_calls(page, identifier)) == before
    page.locator('#classroom-review-start').fill('35')
    page.locator('#classroom-review-end').fill('35.2')
    page.locator('#classroom-review-apply').click()
    page.locator('#classroom-review-open').click()
    detail.locator('summary').click()
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    detail.get_by_role('button', name='回听此原句').last.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_attribute('download', f'classroom-{identifier}-1.wav')
    page.wait_for_function('s => Math.abs(document.getElementById("classroom-player").currentTime - s) < .05', arg=17 * 30 / 101)
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_live_history_summary_time_filter_retains_full_citations_without_model_requests(page):
    from test_classroom_transcripts_browser import calls as asr_calls

    identifier = begin(page)
    for count in range(1, 5): append(page, count)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    before = (len(asr_calls(page, identifier)), len(calls(page, identifier)))
    configure(page, asr=False, summary=False, translation=False); reopen(page, identifier)
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-apply')).to_be_enabled()
    assert page.locator('#classroom-review-end').evaluate('(el) => el.checkValidity()')
    page.locator('#classroom-review-range').check()
    page.locator('#classroom-review-start').fill('0')
    page.locator('#classroom-review-end').fill('1.2345')
    page.locator('#classroom-review-apply').click()
    playwright.expect(page.locator('#classroom-review-entry option')).to_have_count(1)
    assert page.locator('#classroom-review-entry').input_value() == '3'
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-content > article blockquote')).to_have_count(2)
    playwright.expect(page.locator('#classroom-review-content > details blockquote')).to_have_count(402)
    playwright.expect(page.locator('#classroom-review-content')).to_contain_text('原句 3:100')
    playwright.expect(page.locator('#classroom-review-next')).to_be_disabled()
    page.locator('#classroom-review-start').fill('10')
    page.locator('#classroom-review-end').fill('5')
    page.locator('#classroom-review-apply').click()
    playwright.expect(page.locator('#classroom-review-filter-status')).to_contain_text('有效课堂时间')
    playwright.expect(page.locator('#classroom-review-output')).to_be_hidden()
    page.locator('#classroom-review-range').uncheck()
    page.locator('#classroom-review-apply').click()
    playwright.expect(page.locator('#classroom-review-filter-status')).to_contain_text('当前未限制时间')
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    assert (len(asr_calls(page, identifier)), len(calls(page, identifier))) == before
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_live_review_full_bilingual_exports_are_local_frozen_and_source_complete(page):
    import json
    from pathlib import Path

    from test_classroom_transcripts_browser import calls as asr_calls

    identifier = begin(page, translate=True, summarize=False)
    # Ignore the fake microphone's silent worklet frames so injected chunks are
    # identical even while the real download interactions take time.
    page.evaluate('''() => {
      const port = window.testCapture.node.port, original = port.onmessage;
      port.onmessage = event => {
        if (event.data.type !== 'samples' || new Int16Array(event.data.buffer).some(sample => sample !== 0)) original(event);
      };
    }''')
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-translation-info')).to_contain_text('第 1 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-json')).to_be_enabled()
    before = (len(asr_calls(page, identifier)), len(translation_calls(page)))
    reads = []
    page.on('request', lambda request: reads.append(request.url) if '/captures/' in request.url else None)
    with page.expect_download() as download:
        page.locator('#classroom-review-json').click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['kind'] == 'classroom_review_bundle' and payload['scope'] == 'whole_audio_chunk'
    assert payload['capture_snapshot']['state'] == 'open' and payload['capture_snapshot']['chunk_count'] == 1
    assert payload['translation_alignment'] == 'whole-audio-chunk-v1'
    assert payload['translation_receipt']['source_transcript_sha256'] == payload['original_receipts'][0]['result_sha256']
    assert payload['audio_included'] is False and payload['inference_performed'] is False
    with page.expect_download() as download:
        page.locator('#classroom-review-txt').click()
    content = Path(download.value.path()).read_text(encoding='utf-8')
    assert payload['original_receipts'][0]['result']['raw_text'] in content
    assert payload['translation_receipt']['result']['translated_text'] in content
    assert '快照状态：open' in content and '原句 0:100' in content
    assert reads == [] and (len(asr_calls(page, identifier)), len(translation_calls(page))) == before
    append(page, 2)
    playwright.expect(page.locator('#classroom-live-translation-info')).to_contain_text('第 2 段', timeout=20000)
    with page.expect_download() as download:
        page.locator('#classroom-review-json').click()
    assert json.loads(Path(download.value.path()).read_text())['capture_snapshot']['chunk_count'] == 1
    page.locator('#classroom-review-entry').select_option('0')
    playwright.expect(page.locator('#classroom-review-json')).to_be_disabled()
    stop(page)


def test_live_review_match_exports_include_all_pages_and_disable_dirty_results(page):
    import json
    from pathlib import Path

    begin(page, summarize=False)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-open').click()
    detail = page.locator('#classroom-review-content details')
    detail.locator('summary').click()
    query = detail.get_by_role('searchbox', name='本段原句关键词')
    json_button = detail.get_by_role('button', name='下载全部匹配原句与来源 JSON')
    txt_button = detail.get_by_role('button', name='下载全部匹配原句 TXT')
    query.fill('ORIGINAL')
    playwright.expect(json_button).to_be_disabled()
    detail.get_by_role('button', name='查找本段原句').click()
    playwright.expect(detail.locator('blockquote')).to_have_count(50)
    with page.expect_download() as download:
        json_button.click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['scope'] == 'original_segment_matches' and payload['selection']['total'] == 101
    assert payload['selection']['segments'][-1]['id'] == '0:100'
    assert len(payload['original_receipts'][0]['result']['segments']) == 101
    with page.expect_download() as download:
        txt_button.click()
    assert '原句 0:100' in Path(download.value.path()).read_text(encoding='utf-8')
    query.fill('no such phrase')
    playwright.expect(txt_button).to_be_disabled()
    detail.get_by_role('button', name='查找本段原句').click()
    playwright.expect(json_button).to_be_disabled()
    playwright.expect(page.locator('#classroom-review-json')).to_be_enabled()
    page.set_viewport_size({'width': 360, 'height': 800})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    stop(page)


def test_live_review_summary_bundle_reuses_verified_originals_without_models(page):
    import json
    from pathlib import Path

    identifier = begin(page)
    for count in range(1, 5): append(page, count)
    playwright.expect(page.locator('#classroom-live-output')).to_be_visible(timeout=20000)
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    configure(page, asr=False, summary=False, translation=False); reopen(page, identifier)
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-entry').select_option('3')
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-json')).to_be_enabled()
    reads = []
    page.on('request', lambda request: reads.append(request.url) if '/captures/' in request.url else None)
    with page.expect_download() as download:
        page.locator('#classroom-review-json').click()
    payload = json.loads(Path(download.value.path()).read_text())
    assert payload['scope'] == 'whole_summary_window'
    assert [receipt['sequence'] for receipt in payload['original_receipts']] == [0, 1, 2, 3]
    assert payload['summary_receipt']['output']['draft']['points'][0]['citations'] == ['0:0', '3:100']
    with page.expect_download() as download:
        page.locator('#classroom-review-txt').click()
    content = Path(download.value.path()).read_text(encoding='utf-8')
    assert '原句 3:100' in content and '完整窗口原文' in content
    assert payload['original_receipts'][2]['result']['raw_text'] in content
    assert reads == [] and page.evaluate('window.injected') is None


def test_live_review_export_cancelled_by_source_change_cannot_publish_late_file(page):
    begin(page, summarize=False)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段', timeout=20000)
    page.locator('#classroom-review-refresh').click()
    playwright.expect(page.locator('#classroom-review-open')).to_be_enabled()
    page.locator('#classroom-review-open').click()
    playwright.expect(page.locator('#classroom-review-json')).to_be_enabled()
    downloads = []
    page.on('download', lambda download: downloads.append(download))
    page.evaluate('''() => {
      const original = window.LectureClassroomReviewExportClient.file;
      window.LectureClassroomReviewExportClient.file = async (...args) => {
        const result = await original(...args); window.studyReady = true;
        await new Promise(resolve => {window.releaseStudy = resolve;}); window.studySettled = true; return result;
      };
    }''')
    page.locator('#classroom-review-json').click()
    page.wait_for_function('() => window.studyReady')
    page.locator('#classroom-review-mode').select_option('summary')
    playwright.expect(page.locator('#classroom-review-open')).to_be_disabled()
    page.evaluate('window.releaseStudy()')
    page.wait_for_function('() => window.studySettled')
    playwright.expect(page.locator('#classroom-review-output')).to_be_hidden()
    assert downloads == []
    stop(page)


def test_fifteen_second_mode_is_default_locked_and_processes_open_audio(page):
    identifier = begin(page, translate=True, summarize=False)
    playwright.expect(page.locator('#classroom-segment-seconds')).to_have_value('15')
    playwright.expect(page.locator('#classroom-segment-seconds')).to_be_disabled()
    assert page.evaluate('window.testCapture.segmentSeconds') == 15
    inject(page, 240000)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 1 段译文', timeout=20000)
    raw = page.request.get(page.url.rstrip('/') + f'/api/v1/captures/{identifier}/chunks/0/transcript?language=en').json()
    assert raw['sample_count'] == 240000
    stop(page)
    playwright.expect(page.locator('#classroom-segment-seconds')).to_be_enabled()
    page.locator('#classroom-segment-seconds').select_option('30')
    start(page)
    assert page.evaluate('window.testCapture.segmentSeconds') == 30
    stop(page)


def test_ten_second_mode_processes_saved_open_audio(page):
    begin(page, translate=True, summarize=False)
    stop(page)
    page.locator('#classroom-segment-seconds').select_option('10')
    start(page)
    playwright.expect(page.locator('#classroom-segment-seconds')).to_be_disabled()
    assert page.evaluate('window.testCapture.segmentSeconds') == 10
    inject(page, 160000)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 1 段译文', timeout=20000)
    stop(page)


def test_timing_download_has_counts_without_classroom_content(page):
    import json
    from pathlib import Path

    identifier = begin(page, translate=True, summarize=False)
    inject(page, 240000)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 1 段译文', timeout=20000)
    page.locator('.classroom-timing > summary').click()
    playwright.expect(page.locator('#classroom-timing-status')).to_contain_text('第 1 段')
    with page.expect_download() as pending:
        page.locator('#classroom-timing-download').click()
    content = Path(pending.value.path()).read_text()
    report = json.loads(content)
    assert report['scope'] == 'browser_session_request_wait_only'
    assert report['timings']['latest_pair']['sequence'] == 0
    assert report['timings']['counts']['completed'] >= 2
    assert identifier not in content
    assert 'source_text' not in content and 'raw_text' not in content
    stop(page)


def test_overlap_option_locked_during_recording_and_reported(page):
    import json
    from pathlib import Path

    configure(page, translation=True, summary=False)
    option = page.locator('#classroom-live-overlap')
    playwright.expect(option).to_be_enabled()
    playwright.expect(option).not_to_be_checked()
    option.check()
    page.locator('#classroom-live-enabled').check()
    page.locator('#classroom-live-translate').check()
    start(page)
    playwright.expect(option).to_be_disabled()
    inject(page, 480000)
    playwright.expect(page.locator('#classroom-live-raw-info')).to_contain_text('第 1 段', timeout=20000)
    page.locator('.classroom-timing > summary').click()
    with page.expect_download() as information:
        page.locator('#classroom-timing-download').click()
    report = json.loads(Path(information.value.path()).read_text(encoding='utf-8'))
    assert report['scheduling_policy'] == 'bounded-asr-translation-overlap'
    assert report['includes_private_content'] is False
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)


def test_translation_busy_auto_recovers_without_pausing_raw_or_duplicating_saved_work(page):
    identifier = begin(page, translate=True, summarize=False)
    pattern = f'**/captures/{identifier}/chunks/0/translation'
    attempts = []

    def reject_once(route):
        if route.request.method == 'POST':
            attempts.append(route.request.url)
            if len(attempts) == 1:
                route.fulfill(status=429, headers={'Retry-After': '1'}, json={'detail': 'busy'})
                return
        route.continue_()

    page.route(pattern, reject_once)
    append(page, 1)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 1 段译文', timeout=20000)
    assert len(attempts) == 2
    assert page.evaluate('window.testCapture.phase') == 'recording'
    append(page, 2)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('已有 2 段译文', timeout=20000)
    assert len(attempts) == 2
    stop(page)
    playwright.expect(page.locator('#classroom-live-status')).to_contain_text('自动处理结束', timeout=20000)
    entries = translation_index(page, identifier)['entries']
    assert [e['state'] for e in entries[:2]] == ['completed', 'completed']
    # The real worklet can flush a silent microphone tail after injected speech.
    # Empty ASR output is terminal and must not trigger invented translation.
    assert all(e['state'] in ('completed', 'empty') for e in entries)

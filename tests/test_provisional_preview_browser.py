"""Real Chromium/worklet UI with synthetic previews; no native accuracy claim."""
import json
from urllib.parse import parse_qs, urlsplit

from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator
from test_classroom_browser import inject, start
from test_classroom_live_browser import configure, stop
from test_classroom_transcripts_browser import server as synthetic_server
from test_ui_browser import page as browser_page
from test_ui_browser import playwright

from lecture_copilot.capture.preview import PreviewResult

server = synthetic_server
page = browser_page


def test_preview_before_commit_is_literal_and_stable_captions_supersede_it(page):
    def config(route):
        response = route.fetch()
        value = response.json()
        value['asr_available'] = value['translation_available'] = value['preview_available'] = True
        route.fulfill(response=response, json=value)
    page.route('**/ui/config', config)
    requests = []
    def preview(route):
        query = parse_qs(urlsplit(route.request.url).query)
        content = route.request.post_data_buffer
        raw = FakeASR().transcribe('preview.wav', content, 'en')
        raw.raw_text = 'Preview <img src=x onerror="window.injected=1">'
        raw.segments[0].text = raw.raw_text
        tr = FakeTranslator().translate(raw.raw_text)
        value = PreviewResult(start_sample=int(query['start_sample'][0]),
            sample_count=(len(content)-44)//2, transcription=raw, translation=tr,
            translation_status='completed')
        requests.append(value.sample_count)
        route.fulfill(status=200, content_type='application/json', body=value.model_dump_json())
    page.route('**/audio/preview?*', preview)
    page.reload()
    configure(page, translation=True, summary=False)
    page.locator('#classroom-live-enabled').check()
    playwright.expect(page.locator('#classroom-live-preview')).to_be_enabled()
    page.locator('#classroom-live-translate').check()
    page.locator('#classroom-live-preview').check()
    start(page)
    identifier = page.evaluate('window.testCapture.id')
    playwright.expect(page.locator('#classroom-preview-raw')).to_contain_text('Preview <img', timeout=15000)
    assert requests and requests[0] == 48000
    assert page.evaluate('window.injected') is None
    assert page.evaluate('window.testCapture.saved.chunk_count') == 0
    # Committed model work stays on the independent durable path.
    inject(page, 240000)
    playwright.expect(page.locator('#classroom-live-raw')).to_be_visible(timeout=15000)
    playwright.expect(page.locator('#classroom-preview')).to_be_hidden()
    stop(page)
    playwright.expect(page.locator('#classroom-preview')).to_be_hidden()
    capture = page.request.get(page.url.rstrip('/')+f'/api/v1/captures/{identifier}').json()
    assert capture['state'] == 'completed'
    exported = page.request.get(page.url.rstrip('/')+f'/api/v1/captures/{identifier}/transcripts/export?language=en').json()
    assert 'Preview <img' not in json.dumps(exported)

import subprocess
from html.parser import HTMLParser

from fastapi.testclient import TestClient

from lecture_copilot.main import app


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.nodes = {}
        self.duplicates = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            if attrs['id'] in self.nodes:
                self.duplicates.append(attrs['id'])
            self.nodes[attrs['id']] = (tag, attrs, tuple(self.stack))
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
            self.stack.append((tag, attrs))

    def handle_endtag(self, tag):
        for index in range(len(self.stack)-1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return


def test_primary_recording_controls_remain_accessible_outside_closed_options():
    with TestClient(app) as client:
        response = client.get('/')
    page = Page()
    page.feed(response.text)
    assert not page.duplicates
    for identifier in ['classroom-start', 'classroom-stop', 'classroom-title',
                       'classroom-live-enabled', 'classroom-live-translate',
                       'classroom-preview', 'classroom-live-summary']:
        assert not any(tag == 'details' for tag, attrs in page.nodes[identifier][2])
    assert page.nodes['classroom-live-summary'][1]['aria-live'] == 'polite'
    assert 'open' not in page.nodes['classroom-options'][1]
    for identifier in ['classroom-live-preview', 'classroom-live-summarize',
                       'classroom-live-overlap', 'classroom-live-hints',
                       'classroom-segment-seconds', 'classroom-live-language']:
        assert any(attrs.get('id') == 'classroom-options' for tag, attrs in page.nodes[identifier][2])
    # Opt-in processing and source privacy must stay explicit during the redesign.
    for identifier in ['classroom-live-enabled', 'classroom-live-translate', 'classroom-live-preview']:
        assert 'checked' not in page.nodes[identifier][1]
    assert '音频会上传并保存在当前服务端' in response.text


def test_user_translation_opt_in_enables_required_asr_and_disabling_asr_clears_dependents():
    result = subprocess.run(['node', 'tests/js/classroom_options_ui.cjs'], check=False,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'classroom option dependencies passed' in result.stdout

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture, repository  # noqa: F401

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.summaries import get_summary_service
from lecture_copilot.capture.models import CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.summaries import generate_summary
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)
from lecture_copilot.summaries.models import (
    SummaryFailed,
    SummaryOutput,
    SummaryTimeout,
    SummaryUnavailable,
)


class SyntheticSummary:
    """Explicit test-only generation; no model-quality claims."""
    def __init__(self):
        self.calls = []

    def summarize(self, source):
        self.calls.append(source.model_copy(deep=True))
        return SummaryOutput(input_sha256=source.sha256,
            draft={'points': [{'text': '测试归纳，需核对原文。', 'citations': [source.segments[0].id]}]},
            engine='synthetic-summary-test', model_name='fixture-not-real-model',
            request_sha256=source.sha256, inference_seconds=0)


def prepared(repository, count=5, language='en', text=None):  # noqa: F811
    capture = closed_capture(repository, count)
    asr = FakeASR()
    for sequence in range(count):
        result = asr.transcribe(f'classroom-{capture.capture_id}-{sequence:03}.wav',
                               repository.audio(capture.capture_id, sequence), language)
        if text is not None:
            result.raw_text = text
            result.segments = [] if not text else [result.segments[0].model_copy(update={'text': text})]
        repository.save_transcript(capture.capture_id, sequence, language, result)
    return capture


def generate(repository, service, capture, end=3, language='en'):  # noqa: F811
    source = repository.summary_input(capture.capture_id, end, language)
    return generate_summary(repository, service, capture.capture_id, end, language, source.sha256)


def test_windows_restart_resume_first_receipt_raw_preservation_and_export(repository):  # noqa: F811
    capture = prepared(repository)
    originals = [repository.transcript(capture.capture_id, i, 'en') for i in range(5)]
    service = SyntheticSummary()
    first = generate(repository, service, capture)
    assert [s.sequence for s in first.source.sources] == [0, 1, 2, 3]
    assert first.source.segments[1].text == originals[1].result.raw_text
    restarted = SQLiteCaptureRepository(repository.path)
    assert generate(restarted, service, capture) == first
    second = generate(restarted, service, capture, 4)
    assert [s.sequence for s in second.source.sources] == [4]
    assert len(service.calls) == 2
    index = restarted.summary_index(capture.capture_id, 'en')
    assert [e.state for e in index.entries] == ['completed', 'completed']
    exported = json.loads(restarted.export_summaries(capture.capture_id, 'en'))
    assert exported['entries'][0]['summary'] == first.model_dump(mode='json')
    assert exported['capture'] == capture.model_dump(mode='json')
    assert all(restarted.transcript(capture.capture_id, i, 'en') == raw for i, raw in enumerate(originals))
    assert all(e.state == 'missing_transcript' for e in restarted.summary_index(capture.capture_id, 'zh').entries)
    with pytest.raises(SessionConflict):
        generate_summary(restarted, service, capture.capture_id, 4, 'en', 'f' * 64)
    with pytest.raises(SessionNotFound):
        restarted.summary_input(capture.capture_id, 0, 'en')


@pytest.mark.parametrize('text', ['', '\u0085\u001c ', '中文课堂原句', '\ufeff'])
def test_empty_speech_bypasses_model_and_chinese_bom_are_content(repository, text):  # noqa: F811
    capture = prepared(repository, 1, 'zh', text)
    service = SyntheticSummary()
    saved = generate(repository, service, capture, 0, 'zh')
    assert bool(saved.output.draft.points) == bool(text.strip())
    assert len(service.calls) == int(bool(text.strip()))
    if not text.strip():
        assert saved.output.engine == 'no-speech-v1'


def test_missing_input_and_open_capture_do_not_call_model(repository):  # noqa: F811
    capture = closed_capture(repository, 4)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 0, 'en')
    assert repository.summary_index(capture.capture_id, 'en').entries[0].state == 'missing_transcript'
    with pytest.raises(SessionConflict):
        generate_summary(repository, SyntheticSummary(), capture.capture_id, 3, 'en', 'a' * 64)
    open_capture = repository.create(CreateCapture(capture_id=uuid4(), title='open'))
    with pytest.raises(SessionConflict):
        repository.export_summaries(open_capture.capture_id, 'en')


def test_oversize_input_is_explicit_and_not_silently_truncated(repository):  # noqa: F811
    capture = prepared(repository, 4, text='x' * 10000)
    assert repository.summary_index(capture.capture_id, 'en').entries[0].state == 'input_too_large'
    with pytest.raises(ValueError):
        repository.summary_input(capture.capture_id, 3, 'en')
    assert json.loads(repository.export_summaries(capture.capture_id, 'en'))['entries'][0]['summary'] is None


@pytest.mark.parametrize('mutation', ['hash', 'citation', 'duplicate', 'empty', 'blank'])
def test_provider_mismatch_is_rejected_without_saving(repository, mutation):  # noqa: F811
    capture = prepared(repository, 1)
    class Wrong(SyntheticSummary):
        def summarize(self, source):
            result = super().summarize(source)
            if mutation == 'hash': result.input_sha256 = 'f' * 64
            if mutation == 'citation': result.draft.points[0].citations = ['0:999']
            if mutation == 'duplicate': result.draft.points[0].citations *= 2
            if mutation == 'empty': result.draft.points = []
            if mutation == 'blank': result.draft.points[0].text = '  '
            return result
    with pytest.raises(SummaryFailed):
        generate(repository, Wrong(), capture, 0)
    assert repository.summary(capture.capture_id, 0, 'en') is None


@pytest.mark.parametrize('mutation', ['bytes', 'oversize', 'hash', 'quote', 'citation', 'missing_source'])
def test_saved_corruption_fails_closed_on_read_index_export(repository, mutation):  # noqa: F811
    capture = prepared(repository, 1)
    generate(repository, SyntheticSummary(), capture, 0)
    with sqlite3.connect(repository.path) as connection:
        if mutation == 'missing_source':
            connection.execute('DELETE FROM capture_transcripts')
        else:
            data = connection.execute('SELECT data FROM capture_summaries').fetchone()[0]
            if mutation == 'bytes': data = b'bad'
            if mutation == 'oversize': data = b'x' * (512 * 1024 + 1)
            if mutation in ('quote', 'citation'):
                value = json.loads(data)
                if mutation == 'quote': value['source']['segments'][0]['text'] = 'invented'
                else: value['output']['draft']['points'][0]['citations'] = ['0:888']
                data = json.dumps(value).encode()
            checksum = 'f' * 64 if mutation == 'hash' else hashlib.sha256(data).hexdigest()
            connection.execute('UPDATE capture_summaries SET data=?,sha256=?', (data, checksum))
    for operation in [lambda: repository.summary_index(capture.capture_id, 'en'),
                      lambda: repository.export_summaries(capture.capture_id, 'en')]:
        with pytest.raises(SessionCorrupt): operation()
    if mutation != 'missing_source':
        with pytest.raises(SessionCorrupt): repository.summary(capture.capture_id, 0, 'en')


def test_quota_concurrent_first_commit_and_delete_during_generation(repository, monkeypatch):  # noqa: F811
    capture = prepared(repository, 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: generate(repository, SyntheticSummary(), capture, 0), range(2)))
    assert results[0] == results[1]
    from lecture_copilot.capture import summary_store
    second = prepared(repository, 1)
    monkeypatch.setattr(summary_store, 'MAX_SUMMARY_STORAGE_BYTES', 1)
    with pytest.raises(SessionQuota): generate(repository, SyntheticSummary(), second, 0)
    monkeypatch.setattr(summary_store, 'MAX_SUMMARY_STORAGE_BYTES', 64 * 1024 * 1024)
    class Delete(SyntheticSummary):
        def summarize(self, source):
            result = super().summarize(source)
            repository.delete(second.capture_id, 1)
            return result
    with pytest.raises(SessionNotFound): generate(repository, Delete(), second, 0)
    repository.delete(capture.capture_id, 1)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT count(*) FROM capture_summaries').fetchone()[0] == 0


def test_api_private_sources_retry_and_safe_model_errors(repository):  # noqa: F811
    capture = prepared(repository, 1)
    service = SyntheticSummary()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_summary_service] = lambda: service
    try:
        with TestClient(app) as client:
            base = f'/api/v1/captures/{capture.capture_id}/summaries'
            index = client.get(base).json()
            payload = {'language': 'en', 'input_sha256': index['entries'][0]['input_sha256']}
            assert client.post(base + '/0', json={**payload, 'input_sha256': 'f' * 64}).status_code == 409
            for error, status in [(SummaryUnavailable, 503), (SummaryTimeout, 504), (SummaryFailed, 502)]:
                class Failed:
                    def summarize(self, source, error=error):
                        raise error('private transcript diagnostics')
                app.dependency_overrides[get_summary_service] = Failed
                response = client.post(base + '/0', json=payload)
                assert response.status_code == status
                assert 'private transcript' not in response.text
                assert response.headers['cache-control'] == 'no-store'
            app.dependency_overrides[get_summary_service] = lambda: service
            saved = client.post(base + '/0', json=payload)
            assert saved.status_code == 200
            assert client.post(base + '/0', json=payload).json() == saved.json()
            assert len(service.calls) == 1
            assert client.get(base + '/0').json() == saved.json()
            exported = client.get(base + '/export')
            assert exported.status_code == 200 and exported.headers['cache-control'] == 'no-store'
            assert client.post(base + '/0', json={**payload, 'secret': 'private'}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_capture_repository)
        app.dependency_overrides.pop(get_summary_service)


@pytest.mark.parametrize('text,target', [
    ('The discount rate is 5 percent.', '折旧率为5%。'),
    ('The discount rate is 5 percent.', '折现率为5个百分点。'),
    ('Use displacement to calculate average velocity.', '用位移计算平均速率。'),
])
def test_conflicting_new_summary_is_not_saved_but_historical_receipt_is_readable(repository, text, target):  # noqa: F811
    capture = prepared(repository, 1, text=text)
    source = repository.summary_input(capture.capture_id, 0, 'en')
    class ConflictingSummary(SyntheticSummary):
        def summarize(self, value):
            result = super().summarize(value)
            result.draft.points[0].text = target
            return result
    service = ConflictingSummary()
    with pytest.raises(SummaryFailed):
        generate(repository, service, capture, 0)
    assert repository.summary(capture.capture_id, 0, 'en') is None
    assert repository.summary_input(capture.capture_id, 0, 'en') == source
    # Simulate an already persisted historical receipt under the structural contract.
    old = repository.save_summary(capture.capture_id, 0, 'en', source, service.summarize(source))
    assert generate(repository, service, capture, 0) == old

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.capture import translation_store
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)
from lecture_copilot.translation.models import TranslationResult, text_hash


class FakeTranslator:
    def __init__(self): self.calls = []
    def translate(self, text):
        self.calls.append(text)
        parts = [text[i:i + 400] for i in range(0, len(text), 400)]
        return TranslationResult(source_text=text, source_sha256=text_hash(text),
            translated_text='\n'.join('测试译文 7' for _ in parts),
            chunks=[{'source_text': p, 'translated_text': '测试译文 7'} for p in parts],
            engine_version='synthetic-test', model_sha256='a' * 64,
            tokenizer_sha256='b' * 64, inference_seconds=0)


@pytest.fixture
def repository(tmp_path): return SQLiteCaptureRepository(tmp_path / 'sessions.db')


def prepared(repository, count=2):
    capture = closed_capture(repository, count)
    raw = transcribe_chunk(repository, FakeASR(), capture.capture_id, 0, 'en')
    return capture, raw


def test_persistence_exact_source_cache_numeric_review_and_language_isolation(repository):
    capture, raw = prepared(repository)
    service = FakeTranslator()
    first = translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    assert first.result.source_text == raw.result.raw_text
    assert first.result.numeric_review.requires_review  # Fixture inserts a number, not a quality benchmark.
    assert first.source_transcript_sha256 == raw.result_sha256
    assert first.result.translated_text == '测试译文 7'
    restarted = SQLiteCaptureRepository(repository.path)
    assert translate_chunk(restarted, service, capture.capture_id, 0, 'en', raw.result_sha256) == first
    assert len(service.calls) == 1
    assert restarted.translation(capture.capture_id, 0, 'auto') is None
    assert repository.transcript(capture.capture_id, 0, 'en') == raw
    assert [e.state for e in restarted.translation_index(capture.capture_id, 'en').entries] == ['completed', 'missing_transcript']


def test_recovered_translation_marker_survives_storage_restart_and_bilingual_export(repository):
    capture, raw = prepared(repository, count=1)
    result = FakeTranslator().translate(raw.result.raw_text)
    result.chunks[0].decode_recovery = 'punctuation_split_after_decode_limit'
    saved = repository.save_translation(capture.capture_id, 0, 'en', raw.result_sha256, result)
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.translation(capture.capture_id, 0, 'en') == saved
    assert restarted.transcript(capture.capture_id, 0, 'en') == raw
    exported = json.loads(restarted.export_translations(capture.capture_id, 'en', 'json'))
    assert exported['entries'][0]['translation']['result']['chunks'][0]['decode_recovery'] == result.chunks[0].decode_recovery
    assert '分句恢复' in restarted.export_translations(capture.capture_id, 'en', 'txt').decode()


@pytest.mark.parametrize('language,text,state', [
    ('en', '', 'empty'), ('en', '\u0085\n', 'empty'), ('zh', '中文', 'unsupported_language'),
    ('en', 'a' * 6001, 'unsupported_text'), ('en', 'raw\x00text', 'unsupported_text')])
def test_untranslatable_status_is_explicit_and_never_inferred(repository, language, text, state):
    capture = closed_capture(repository, 1)
    result = FakeASR().transcribe(f'classroom-{capture.capture_id}-000.wav', repository.audio(capture.capture_id, 0), language)
    result.raw_text = text; result.segments = [] if not text else [result.segments[0].model_copy(update={'text': text})]
    raw = repository.save_transcript(capture.capture_id, 0, language, result)
    service = FakeTranslator()
    assert repository.translation_index(capture.capture_id, language).entries[0].state == state
    with pytest.raises(ValueError):
        translate_chunk(repository, service, capture.capture_id, 0, language, raw.result_sha256)
    assert service.calls == [] and repository.transcript(capture.capture_id, 0, language) == raw


def test_wrong_source_digest_and_provider_source_rejected(repository):
    capture, raw = prepared(repository)
    service = FakeTranslator()
    with pytest.raises(SessionConflict):
        translate_chunk(repository, service, capture.capture_id, 0, 'en', 'f' * 64)
    assert service.calls == []
    result = service.translate('different')
    with pytest.raises(ValueError):
        repository.save_translation(capture.capture_id, 0, 'en', raw.result_sha256, result)
    assert repository.translation(capture.capture_id, 0, 'en') is None


@pytest.mark.parametrize('sql,value', [
    ('data', b'corrupt'), ('data', 'text corruption'), ('data', b'x' * (256 * 1024 + 1)),
    ('result_sha256', 'f' * 64), ('source_sha256', 'f' * 64)])
def test_corruption_blocks_read_retry_progress_and_export(repository, sql, value):
    capture, raw = prepared(repository)
    service = FakeTranslator()
    translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    with sqlite3.connect(repository.path) as connection:
        connection.execute(f'UPDATE capture_translations SET {sql}=?', (value,))
    for operation in [lambda: repository.translation(capture.capture_id, 0, 'en'),
        lambda: repository.translation_index(capture.capture_id, 'en'),
        lambda: repository.export_translations(capture.capture_id, 'en', 'json'),
        lambda: translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)]:
        with pytest.raises(SessionCorrupt): operation()
    assert len(service.calls) == 1


def test_concurrent_first_write_quota_and_delete_cascade(repository, monkeypatch):
    capture, raw = prepared(repository)
    service = FakeTranslator(); result = service.translate(raw.result.raw_text)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: repository.save_translation(capture.capture_id, 0, 'en', raw.result_sha256, result), range(2)))
    assert outcomes[0] == outcomes[1]
    raw2 = transcribe_chunk(repository, FakeASR(), capture.capture_id, 1, 'en')
    monkeypatch.setattr(translation_store, 'MAX_TRANSLATION_STORAGE_BYTES', 0)
    assert repository.save_translation(capture.capture_id, 0, 'en', raw.result_sha256, result) == outcomes[0]
    with pytest.raises(SessionQuota): translate_chunk(repository, service, capture.capture_id, 1, 'en', raw2.result_sha256)
    repository.delete(capture.capture_id, 2)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT count(*) FROM capture_translations').fetchone()[0] == 0


def test_delete_during_inference_cannot_recreate_results(repository):
    capture, raw = prepared(repository)
    class Deleting(FakeTranslator):
        def translate(self, text):
            result = super().translate(text); repository.delete(capture.capture_id, 2); return result
    with pytest.raises(SessionNotFound):
        translate_chunk(repository, Deleting(), capture.capture_id, 0, 'en', raw.result_sha256)


def test_bilingual_exports_are_source_preserving_cached_and_bounded(repository, monkeypatch):
    from lecture_copilot.capture import exporting
    capture, raw = prepared(repository)
    service = FakeTranslator()
    translated = translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    data = repository.export_translations(capture.capture_id, 'en', 'json'); value = json.loads(data)
    assert value['entries'][0]['transcript'] == raw.model_dump(mode='json')
    assert value['entries'][0]['translation'] == translated.model_dump(mode='json')
    assert value['entries'][1]['state'] == 'missing_transcript'
    assert value['counts']['completed'] == value['counts']['missing_transcript'] == 1
    text = repository.export_translations(capture.capture_id, 'en', 'txt').decode()
    assert raw.result.raw_text in text and translated.result.translated_text in text
    assert '录制状态：interrupted' in text and '数字表面值' in text
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data))
    assert repository.export_translations(capture.capture_id, 'en', 'json') == data
    monkeypatch.setattr(exporting, 'MAX_EXPORT_BYTES', len(data) - 1)
    with pytest.raises(SessionQuota): repository.export_translations(capture.capture_id, 'en', 'json')
    assert len(service.calls) == 1


def test_private_api_cache_and_expected_source(repository):
    capture, raw = prepared(repository); service = FakeTranslator()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_translation_service] = lambda: service
    try:
        with TestClient(app) as client:
            base = f'/api/v1/captures/{capture.capture_id}'
            path = base + '/chunks/0/translation'
            payload = {'language': 'en', 'source_transcript_sha256': raw.result_sha256}
            first = client.post(path, json=payload)
            assert first.status_code == 200 and first.headers['cache-control'] == 'no-store'
            assert client.post(path, json=payload).json() == first.json() == client.get(path).json()
            assert client.post(path, json={**payload, 'source_transcript_sha256': 'f' * 64}).status_code == 409
            assert client.post(path, json={**payload, 'replace': True}).status_code == 422
            assert client.get(base + '/translations').json()['entries'][0]['state'] == 'completed'
            for format in ['json', 'txt']:
                response = client.get(base + '/translations/export?format=' + format)
                assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            assert len(service.calls) == 1
    finally: app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_duplicate_requests_share_translation_slot_with_short_workflow(repository):
    import asyncio
    import time

    import httpx
    capture, raw = prepared(repository)
    class Slow(FakeTranslator):
        def __init__(self): super().__init__(); self.active = self.maximum = 0
        def translate(self, text):
            self.active += 1; self.maximum = max(self.maximum, self.active)
            try: time.sleep(.05); return super().translate(text)
            finally: self.active -= 1
    service = Slow()
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_translation_service] = lambda: service
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            path = f'/api/v1/captures/{capture.capture_id}/chunks/0/translation'
            payload = {'language': 'en', 'source_transcript_sha256': raw.result_sha256}
            a,b,c = await asyncio.gather(client.post(path,json=payload),client.post(path,json=payload),
                client.post('/api/v1/translation/translate',json={'text':'Short input.'}))
            assert all(r.status_code in (200, 429) for r in (a, b, c))
            # A third uncached request may exceed bounded admission. Retrying after
            # completion must still deduplicate the saved translation.
            if a.status_code == 429:
                assert a.headers['Retry-After'] == '1'
                a = await client.post(path, json=payload)
            if b.status_code == 429:
                assert b.headers['Retry-After'] == '1'
                b = await client.post(path, json=payload)
            if c.status_code == 429:
                assert c.headers['Retry-After'] == '1'
                c = await client.post('/api/v1/translation/translate', json={'text':'Short input.'})
            assert a.status_code == b.status_code == c.status_code == 200
            assert a.json() == b.json() and len(service.calls) == 2 and service.maximum == 1
    finally: app.dependency_overrides.clear()


@pytest.mark.parametrize('error,status', [
    ('TranslationUnavailable', 503), ('TranslationTimeout', 504), ('TranslationFailed', 502)])
def test_api_failure_keeps_raw_and_committed_prefix(repository, error, status):
    from lecture_copilot.translation import models
    capture, raw = prepared(repository)
    class Failing:
        def translate(self, text): raise getattr(models, error)('private fixture detail')
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_translation_service] = lambda: Failing()
    try:
        with TestClient(app) as client:
            path = f'/api/v1/captures/{capture.capture_id}/chunks/0/translation'
            response = client.post(path, json={'language': 'en', 'source_transcript_sha256': raw.result_sha256})
            assert response.status_code == status and response.headers['cache-control'] == 'no-store'
            assert 'private fixture detail' not in response.text
            assert repository.transcript(capture.capture_id, 0, 'en') == raw
            assert repository.translation(capture.capture_id, 0, 'en') is None
    finally: app.dependency_overrides.clear()


def test_provider_source_mismatch_and_oversized_storage_are_rejected(repository, monkeypatch):
    from lecture_copilot.translation.models import TranslationFailed
    capture, raw = prepared(repository)
    class Wrong(FakeTranslator):
        def translate(self, text): return super().translate('wrong input')
    with pytest.raises(TranslationFailed): translate_chunk(repository, Wrong(), capture.capture_id, 0, 'en', raw.result_sha256)
    monkeypatch.setattr(translation_store, 'MAX_RESULT_BYTES', 100)
    with pytest.raises(SessionQuota): translate_chunk(repository, FakeTranslator(), capture.capture_id, 0, 'en', raw.result_sha256)
    assert repository.translation(capture.capture_id, 0, 'en') is None

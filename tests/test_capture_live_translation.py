"""Explicit open-prefix translation with immutable raw evidence and legacy plans."""
import hashlib
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from test_capture_live import append, opened
from test_capture_live import repository as capture_repository
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.capture.live import LivePlan, StartLive
from lecture_copilot.capture.models import CloseCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionNotFound

repository = capture_repository


def source(repository, *, enabled=True, language='en'):
    capture = opened(repository)
    repository.start_live(capture.capture_id, language, translate_chinese=enabled)
    append(repository, capture, 0)
    raw = transcribe_chunk(repository, FakeASR(), capture.capture_id, 0, language)
    return capture, raw


def test_open_translation_opt_in_exact_source_restart_and_closed_tail(repository):
    capture, raw = source(repository)
    service = FakeTranslator()
    first = translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    assert first.result.source_text == raw.result.raw_text and first.result.numeric_review.requires_review
    assert repository.transcript(capture.capture_id, 0, 'en') == raw
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.load(capture.capture_id).live_plan.translate_chinese
    assert translate_chunk(restarted, service, capture.capture_id, 0, 'en', raw.result_sha256) == first
    assert len(service.calls) == 1
    with pytest.raises(SessionConflict): restarted.start_live(capture.capture_id, 'en', translate_chinese=False)
    with pytest.raises(SessionConflict): translate_chunk(restarted, service, capture.capture_id, 0, 'en', 'f' * 64)
    with pytest.raises(SessionConflict): restarted.export_translations(capture.capture_id, 'en', 'json')
    append(restarted, capture, 1, samples=1600)
    result = FakeASR().transcribe(f'classroom-{capture.capture_id}-001.wav', restarted.audio(capture.capture_id, 1), 'en')
    with pytest.raises(SessionConflict): restarted.save_translation(capture.capture_id, 1, 'en', raw.result_sha256, service.translate(result.raw_text))
    restarted.close(capture.capture_id, CloseCapture(expected_chunks=2, state='completed'))
    tail = transcribe_chunk(restarted, FakeASR(), capture.capture_id, 1, 'en')
    translate_chunk(restarted, service, capture.capture_id, 1, 'en', tail.result_sha256)
    export = json.loads(restarted.export_translations(capture.capture_id, 'en', 'json'))
    assert export['counts']['completed'] == 2 and export['capture']['live_plan']['translate_chinese']
    assert restarted.translation(capture.capture_id, 0, 'en') == first


def test_unselected_live_translation_cannot_infer_but_closed_manual_still_works(repository):
    capture, raw = source(repository, enabled=False)
    service = FakeTranslator()
    with pytest.raises(SessionConflict): translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    assert service.calls == []
    repository.close(capture.capture_id, CloseCapture(expected_chunks=1, state='interrupted'))
    assert translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)


def test_legacy_checksum_plan_remains_disabled_and_is_not_rewritten(repository):
    capture, raw = source(repository, enabled=False)
    with sqlite3.connect(repository.path) as connection:
        value = json.loads(connection.execute('SELECT data FROM capture_live').fetchone()[0])
        value.pop('translate_chinese')
        value.pop('summarize_chinese')
        legacy = json.dumps(value).encode()
        checksum = hashlib.sha256(legacy).hexdigest()
        connection.execute('UPDATE capture_live SET data=?,sha256=?', (legacy, checksum))
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.load(capture.capture_id).live_plan.translate_chinese is False
    assert restarted.start_live(capture.capture_id, 'en').live_plan.translate_chinese is False
    with pytest.raises(SessionConflict): translate_chunk(restarted, FakeTranslator(), capture.capture_id, 0, 'en', raw.result_sha256)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT data,sha256 FROM capture_live').fetchone() == (legacy, checksum)


@pytest.mark.parametrize('value', ['true', 1, None])
def test_translation_opt_in_requires_boolean_in_api_and_stored_plan(value):
    for model in (StartLive, LivePlan):
        with pytest.raises(ValueError): model(translate_chinese=value)
    with pytest.raises(ValueError): StartLive(language='zh', translate_chinese=True)


def test_corrupt_live_translation_plan_blocks_work(repository):
    capture, raw = source(repository)
    with sqlite3.connect(repository.path) as connection:
        connection.execute("UPDATE capture_live SET sha256=?", ('f' * 64,))
    service = FakeTranslator()
    with pytest.raises(SessionCorrupt): translate_chunk(repository, service, capture.capture_id, 0, 'en', raw.result_sha256)
    assert service.calls == []


def test_translation_allows_concurrent_audio_append_close_and_delete_cannot_resurrect(repository):
    capture, raw = source(repository)
    class Appending(FakeTranslator):
        def translate(self, text):
            append(repository, capture, 1)
            repository.close(capture.capture_id, CloseCapture(expected_chunks=2, state='completed'))
            return super().translate(text)
    assert translate_chunk(repository, Appending(), capture.capture_id, 0, 'en', raw.result_sha256)
    other, other_raw = source(repository)
    class Deleting(FakeTranslator):
        def translate(self, text):
            repository.delete(other.capture_id, 1)
            return super().translate(text)
    with pytest.raises(SessionNotFound): translate_chunk(repository, Deleting(), other.capture_id, 0, 'en', other_raw.result_sha256)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT count(*) FROM capture_translations WHERE capture_id=?', (str(other.capture_id),)).fetchone()[0] == 0


def test_automatic_detection_translation_uses_detected_language_and_api_pins_option(repository):
    capture, raw = source(repository, language='auto')
    service = FakeTranslator()
    assert translate_chunk(repository, service, capture.capture_id, 0, 'auto', raw.result_sha256)
    app.dependency_overrides[get_capture_repository] = lambda: repository
    app.dependency_overrides[get_translation_service] = lambda: service
    try:
        with TestClient(app) as client:
            other = opened(repository); base = f'/api/v1/captures/{other.capture_id}'
            payload = {'language': 'auto', 'translate_chinese': True}
            response = client.post(base + '/live-plan', json=payload)
            assert response.status_code == 200 and response.json()['live_plan']['translate_chinese']
            assert response.headers['cache-control'] == 'no-store'
            assert client.post(base + '/live-plan', json={**payload, 'translate_chinese': False}).status_code == 409
            assert client.post(base + '/live-plan', json={**payload, 'language': 'zh'}).status_code == 422
            append(repository, other, 0)
            result = FakeASR().transcribe(f'classroom-{other.capture_id}-000.wav', repository.audio(other.capture_id, 0), 'zh')
            result.language = 'zh'
            native = repository.save_transcript(other.capture_id, 0, 'auto', result)
            before = len(service.calls)
            assert client.get(base + '/translations?language=auto').json()['entries'][0]['state'] == 'unsupported_language'
            response = client.post(base + '/chunks/0/translation', json={'language': 'auto', 'source_transcript_sha256': native.result_sha256})
            assert response.status_code == 422 and len(service.calls) == before
    finally:
        app.dependency_overrides.pop(get_capture_repository)
        app.dependency_overrides.pop(get_translation_service)


def test_fifteen_second_open_transcription_translation_summary_and_restart(repository):
    from test_capture_summaries import SyntheticSummary

    from lecture_copilot.capture.summaries import generate_summary

    capture = opened(repository)
    repository.start_live(capture.capture_id, 'en', translate_chinese=True)
    translator = FakeTranslator()
    for sequence in range(4):
        append(repository, capture, sequence, samples=240000)
        raw = transcribe_chunk(repository, FakeASR(), capture.capture_id, sequence, 'en')
        translated = translate_chunk(
            repository, translator, capture.capture_id, sequence, 'en', raw.result_sha256,
        )
        assert raw.start_sample == sequence * 240000
        assert raw.sample_count == translated.sample_count == 240000
    source = repository.summary_input(capture.capture_id, 3, 'en')
    summary = generate_summary(repository, SyntheticSummary(), capture.capture_id, 3, 'en', source.sha256)
    assert sum(s.sample_count for s in summary.source.sources) == 16000 * 60
    restored = SQLiteCaptureRepository(repository.path)
    last = restored.transcript(capture.capture_id, 3, 'en')
    translate_chunk(restored, translator, capture.capture_id, 3, 'en', last.result_sha256)
    assert len(translator.calls) == 4
    append(restored, capture, 4, samples=1600)
    with pytest.raises(SessionConflict):
        transcribe_chunk(restored, FakeASR(), capture.capture_id, 4, 'en')
    restored.close(capture.capture_id, CloseCapture(expected_chunks=5, state='completed'))
    tail = transcribe_chunk(restored, FakeASR(), capture.capture_id, 4, 'en')
    translate_chunk(restored, translator, capture.capture_id, 4, 'en', tail.result_sha256)
    assert json.loads(restored.export_translations(capture.capture_id, 'en', 'json'))['counts']['completed'] == 5

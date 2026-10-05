"""Selected live models, legacy recipe persistence and closed manual processing."""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_capture_live import append, opened
from test_capture_live import repository as capture_repository
from test_capture_summaries import SyntheticSummary
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture.live import LivePlan, StartLive
from lecture_copilot.capture.models import CloseCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.summaries import generate_summary
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt

repository = capture_repository


def test_optional_summaries_do_not_block_raw_or_translation_and_closed_manual_still_works(repository):
    capture = opened(repository)
    selected = repository.start_live(capture.capture_id, 'en', summarize_chinese=False, translate_chinese=True)
    translator = FakeTranslator()
    for sequence in range(4):
        append(repository, capture, sequence)
        raw = transcribe_chunk(repository, FakeASR(), capture.capture_id, sequence, 'en')
        assert translate_chunk(repository, translator, capture.capture_id, sequence, 'en', raw.result_sha256)
    summary = SyntheticSummary()
    assert repository.summary_index(capture.capture_id, 'en').entries == []
    with pytest.raises(SessionConflict): generate_summary(repository, summary, capture.capture_id, 3, 'en', 'f' * 64)
    assert summary.calls == [] and len(translator.calls) == 4
    restarted = SQLiteCaptureRepository(repository.path)
    assert restarted.load(capture.capture_id).live_plan == selected.live_plan
    with pytest.raises(SessionConflict): restarted.start_live(capture.capture_id, 'en', summarize_chinese=True, translate_chinese=True)
    restarted.close(capture.capture_id, CloseCapture(expected_chunks=4, state='completed'))
    source = restarted.summary_input(capture.capture_id, 3, 'en')
    assert generate_summary(restarted, summary, capture.capture_id, 3, 'en', source.sha256)
    assert len(summary.calls) == 1


@pytest.mark.parametrize('translation', [False, True])
def test_both_legacy_shapes_keep_summaries_enabled_without_rewriting(repository, translation):
    capture = opened(repository)
    repository.start_live(capture.capture_id, 'en', translate_chinese=translation)
    with sqlite3.connect(repository.path) as connection:
        value = json.loads(connection.execute('SELECT data FROM capture_live').fetchone()[0])
        value.pop('summarize_chinese')
        if not translation: value.pop('translate_chinese')
        legacy = json.dumps(value).encode(); digest = hashlib.sha256(legacy).hexdigest()
        connection.execute('UPDATE capture_live SET data=?,sha256=?', (legacy, digest))
    restarted = SQLiteCaptureRepository(repository.path)
    plan = restarted.start_live(capture.capture_id, 'en', translate_chinese=translation).live_plan
    assert plan.summarize_chinese is True and plan.translate_chinese is translation
    with pytest.raises(SessionConflict): restarted.start_live(capture.capture_id, 'en', summarize_chinese=False, translate_chinese=translation)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT data,sha256 FROM capture_live').fetchone() == (legacy, digest)


@pytest.mark.parametrize('option', [None, 1, 'false'])
def test_summary_choice_strict_boolean_in_requests_and_checksummed_storage(repository, option):
    for model in (StartLive, LivePlan):
        with pytest.raises(ValueError): model(summarize_chinese=option)
    capture = opened(repository); repository.start_live(capture.capture_id, 'en')
    with sqlite3.connect(repository.path) as connection:
        value = json.loads(connection.execute('SELECT data FROM capture_live').fetchone()[0])
        value['summarize_chinese'] = option
        data = json.dumps(value).encode()
        connection.execute('UPDATE capture_live SET data=?,sha256=?', (data, hashlib.sha256(data).hexdigest()))
    with pytest.raises(SessionCorrupt): repository.load(capture.capture_id)


def test_summary_option_binding_race_pins_exactly_one_plan(repository):
    capture = opened(repository)
    def bind(choice):
        try: return repository.start_live(capture.capture_id, 'en', summarize_chinese=choice).live_plan.summarize_chinese
        except SessionConflict: return 'conflict'
    with ThreadPoolExecutor(max_workers=2) as pool:
        choices = list(pool.map(bind, [False, True]))
    assert choices.count('conflict') == 1
    assert repository.load(capture.capture_id).live_plan.summarize_chinese == next(v for v in choices if v != 'conflict')


def test_api_asr_only_configuration_is_durable_and_retries_identical(repository):
    capture = opened(repository); app.dependency_overrides[get_capture_repository] = lambda: repository
    try:
        with TestClient(app) as client:
            base = f'/api/v1/captures/{capture.capture_id}/live-plan'
            body = {'language': 'auto', 'summarize_chinese': False, 'translate_chinese': False}
            first = client.post(base, json=body)
            assert first.status_code == 200 and first.headers['cache-control'] == 'no-store'
            assert first.json()['live_plan']['summarize_chinese'] is False
            assert client.post(base, json=body).json() == first.json()
            assert client.post(base, json={**body, 'summarize_chinese': True}).status_code == 409
            assert client.post(base, json={**body, 'summarize_chinese': 'false'}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_capture_repository)


def test_disabled_open_summary_index_does_not_hide_existing_receipts(repository):
    capture = opened(repository); repository.start_live(capture.capture_id, 'en')
    for sequence in range(4):
        append(repository, capture, sequence)
        transcribe_chunk(repository, FakeASR(), capture.capture_id, sequence, 'en')
    source = repository.summary_input(capture.capture_id, 3, 'en')
    generate_summary(repository, SyntheticSummary(), capture.capture_id, 3, 'en', source.sha256)
    with sqlite3.connect(repository.path) as connection:
        value = json.loads(connection.execute('SELECT data FROM capture_live').fetchone()[0])
        value['summarize_chinese'] = False
        data = json.dumps(value).encode()
        connection.execute('UPDATE capture_live SET data=?,sha256=?', (data, hashlib.sha256(data).hexdigest()))
    with pytest.raises(SessionCorrupt): repository.summary_index(capture.capture_id, 'en')

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_asr_hints import recipe
from test_capture import wav
from test_capture_decoding import HintASR
from test_capture_summaries import SyntheticSummary
from test_capture_transcripts import FakeASR
from test_courses import pack, review

from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.api.courses import get_course_repository
from lecture_copilot.api.summaries import get_summary_service
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.capture.live import LivePlan
from lecture_copilot.capture.models import CloseCapture, CreateCapture
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.summaries import generate_summary
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.courses.repository import SQLiteCourseRepository
from lecture_copilot.main import app
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionNotFound


@pytest.fixture
def repository(tmp_path):
    return SQLiteCaptureRepository(tmp_path / 'captures.db')


def opened(repository):
    return repository.create(CreateCapture(capture_id=uuid4(), title='Live classroom'))


def append(repository, capture, sequence, samples=480000):
    return repository.append(capture.capture_id, sequence, wav(samples, value=123))


def test_opt_in_full_committed_chunks_immutable_hints_and_tail_after_close(repository):
    capture = opened(repository)
    append(repository, capture, 0)
    with pytest.raises(SessionConflict): transcribe_chunk(repository, HintASR(), capture.capture_id, 0, 'en')
    hints = recipe()
    selected = repository.start_live(capture.capture_id, 'en', hints)
    assert selected.live_plan.language == 'en' and selected.decoding_hints == hints
    assert repository.start_live(capture.capture_id, 'en', hints) == selected
    with pytest.raises(SessionConflict): repository.start_live(capture.capture_id, 'auto')
    with pytest.raises(SessionConflict): repository.start_live(capture.capture_id, 'en', recipe('other'))
    service = HintASR()
    raw = transcribe_chunk(repository, service, capture.capture_id, 0, 'en')
    assert raw.result.decoding_hints == hints
    restarted = SQLiteCaptureRepository(repository.path)
    assert transcribe_chunk(restarted, service, capture.capture_id, 0, 'en') == raw
    with pytest.raises(SessionConflict): transcribe_chunk(restarted, service, capture.capture_id, 0, 'zh')
    append(restarted, capture, 1, 1600)
    with pytest.raises(SessionConflict): transcribe_chunk(restarted, service, capture.capture_id, 1, 'en')
    closed = restarted.close(capture.capture_id, CloseCapture(expected_chunks=2, state='completed'))
    tail = transcribe_chunk(restarted, service, capture.capture_id, 1, 'en')
    assert tail.result.decoding_hints == hints and closed.live_plan == selected.live_plan
    assert len(service.calls) == 2


@pytest.mark.parametrize("samples", [160000, 240000, 480000])
def test_live_full_windows_survive_append_restart_and_close_without_rewrite(repository, samples):
    capture = opened(repository); repository.start_live(capture.capture_id, 'en')
    for sequence in range(4):
        append(repository, capture, sequence, samples)
        transcribe_chunk(repository, FakeASR(), capture.capture_id, sequence, 'en')
    source = repository.summary_input(capture.capture_id, 3, 'en')
    service = SyntheticSummary()
    first = generate_summary(repository, service, capture.capture_id, 3, 'en', source.sha256)
    assert repository.load(capture.capture_id).state == 'open'
    with pytest.raises(SessionNotFound): repository.summary_input(capture.capture_id, 0, 'en')
    append(repository, capture, 4, samples)
    transcribe_chunk(repository, FakeASR(), capture.capture_id, 4, 'en')
    restarted = SQLiteCaptureRepository(repository.path)
    assert [e.end_sequence for e in restarted.summary_index(capture.capture_id, 'en').entries] == [3]
    assert restarted.summary(capture.capture_id, 3, 'en') == first
    with pytest.raises(SessionNotFound): restarted.summary_input(capture.capture_id, 4, 'en')
    append(restarted, capture, 5, 1600)
    restarted.close(capture.capture_id, CloseCapture(expected_chunks=6, state='interrupted'))
    transcribe_chunk(restarted, FakeASR(), capture.capture_id, 5, 'en')
    tail_input = restarted.summary_input(capture.capture_id, 5, 'en')
    tail = generate_summary(restarted, service, capture.capture_id, 5, 'en', tail_input.sha256)
    assert restarted.summary(capture.capture_id, 3, 'en') == first
    assert len(service.calls) == 2 and [s.sequence for s in tail.source.sources] == [4, 5]
    assert json.loads(restarted.export_summaries(capture.capture_id, 'en'))['capture']['live_plan']['language'] == 'en'


def test_live_inference_and_capture_append_do_not_hold_the_same_lock(repository):
    capture = opened(repository); repository.start_live(capture.capture_id, 'auto')
    append(repository, capture, 0)
    class AppendDuring(FakeASR):
        def transcribe(self, *args):
            append(repository, capture, 1)
            return super().transcribe(*args)
    result = transcribe_chunk(repository, AppendDuring(), capture.capture_id, 0, 'auto')
    assert result.sequence == 0 and repository.load(capture.capture_id).chunk_count == 2
    assert result.result.decoding_hints is None


@pytest.mark.parametrize('variant', ['checksum', 'oversize', 'schema', 'recipe'])
def test_live_plan_corruption_blocks_read_and_new_inference(repository, variant):
    capture = opened(repository); repository.start_live(capture.capture_id, 'en', recipe())
    append(repository, capture, 0)
    with sqlite3.connect(repository.path) as connection:
        data = (b'x' * 1025 if variant == 'oversize' else b'{}' if variant == 'schema'
                else LivePlan(language='en', decoding_hints_sha256='f' * 64).model_dump_json().encode())
        checksum = 'f' * 64 if variant == 'checksum' else hashlib.sha256(data).hexdigest()
        connection.execute('UPDATE capture_live SET data=?,sha256=?', (data, checksum))
    with pytest.raises(SessionCorrupt): repository.load(capture.capture_id)
    service = HintASR()
    with pytest.raises(SessionCorrupt): transcribe_chunk(repository, service, capture.capture_id, 0, 'en')
    assert service.calls == []


def test_plan_race_selects_one_and_delete_cascades_prevents_resurrection(repository):
    capture = opened(repository)
    def start(language):
        try: return repository.start_live(capture.capture_id, language).live_plan.language
        except SessionConflict: return 'conflict'
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(start, ['en', 'auto']))
    assert values.count('conflict') == 1
    append(repository, capture, 0)
    language = repository.load(capture.capture_id).live_plan.language
    class Delete(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args); repository.delete(capture.capture_id, 1); return result
    with pytest.raises(SessionNotFound): transcribe_chunk(repository, Delete(), capture.capture_id, 0, language)
    with sqlite3.connect(repository.path) as connection:
        assert connection.execute('SELECT count(*) FROM capture_live').fetchone()[0] == 0


def test_api_explicit_plan_stale_course_validation_pin_and_resume(repository, tmp_path):
    course_store = SQLiteCourseRepository(tmp_path / 'courses.db')
    service = HintASR()
    overrides = {get_capture_repository: lambda: repository, get_course_repository: lambda: course_store,
                 get_transcription_service: lambda: service, get_summary_service: SyntheticSummary}
    app.dependency_overrides.update(overrides)
    try:
        with TestClient(app) as client:
            capture = opened(repository); base = f'/api/v1/captures/{capture.capture_id}'
            original = pack(client); course_id = original['course_id']; client.post('/api/v1/courses', json=original)
            client.patch(f'/api/v1/courses/{course_id}/reviews', json=review())
            body = {'language': 'en', 'use_course_hints': True, 'course_id': course_id, 'course_version': 1}
            assert client.post(base + '/live-plan', json=body).status_code == 409
            assert repository.load(capture.capture_id).live_plan is None
            response = client.post(base + '/live-plan', json={**body, 'course_version': 2})
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            assert client.post(base + '/live-plan', json={'language': 'zh', 'use_course_hints': True}).status_code == 422
            client.patch(f'/api/v1/courses/{course_id}/reviews', json=review(2))
            for sequence in range(4):
                append(repository, capture, sequence)
                raw = client.post(base + f'/chunks/{sequence}/transcript', json={'language': 'en'})
                assert raw.status_code == 200 and raw.json()['result']['decoding_hints']['course']['course_version'] == 2
            index = client.get(base + '/summaries').json()
            result = client.post(base + '/summaries/3', json={'language': 'en', 'input_sha256': index['entries'][0]['input_sha256']})
            assert result.status_code == 200
            assert client.get(base).json()['state'] == 'open'
    finally:
        for key in overrides: app.dependency_overrides.pop(key)

"""Actual spawn lifecycle with a replaceable, deterministic local translator."""

import json
import os
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_translation import result_data

from lecture_copilot.config import settings
from lecture_copilot.main import app
from lecture_copilot.translation.models import (
    MAX_RESULT_BYTES,
    TranslationFailed,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.service import IsolatedTranslationService
from lecture_copilot.translation.warm_service import WarmTranslationService
from lecture_copilot.translation.warm_worker import serve_worker


class CountingTranslator:
    def __init__(self, model_path):
        self.model_path = model_path
        with (model_path / 'loads').open('a') as stream:
            stream.write('loaded\n')

    def translate(self, text):
        if text == 'hang':
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            time.sleep(60)  # Isolated child only; the parent must terminate/kill it.
        if text == 'crash':
            os._exit(31)
        if text == 'failed':
            raise RuntimeError('private input must not escape')
        if text == 'unavailable':
            raise TranslationUnavailable('private local path')
        time.sleep(0.02)
        return TranslationResult.model_validate(result_data('wrong' if text == 'mismatch' else text))


def counting_worker(connection, model_path):
    serve_worker(connection, model_path, CountingTranslator)


def invalid_worker(connection, model_path):
    while True:
        request = json.loads(connection.recv_bytes(2048))
        directory = Path(request['directory'])
        text = json.loads((directory / 'manifest.json').read_text())['text']
        with (model_path / 'jobs').open('a', encoding='utf-8') as stream:
            stream.write(str(directory) + '\n')
        if text != 'missing':
            payload = {'malformed': '{', 'oversize': 'x' * (MAX_RESULT_BYTES + 1),
                       'wrong_type': '[]'}[text]
            (directory / 'result.json').write_text(payload)
        connection.send_bytes(request['request_id'].encode('ascii'))


def wrong_ack_worker(connection, model_path):
    connection.recv_bytes(2048)
    connection.send_bytes(b'wrong')
    connection.close()


def oversized_ack_worker(connection, model_path):
    connection.recv_bytes(2048)
    connection.send_bytes(b'x' * 65)
    connection.close()


@pytest.fixture(autouse=True)
def translation_presence(monkeypatch):
    monkeypatch.setattr('lecture_copilot.translation.service.translation_available', lambda _: True)


def test_lazy_reuse_serialization_exact_source_and_unicode_paths(tmp_path):
    model = tmp_path / '模型 陆俊昊'
    model.mkdir()
    service = WarmTranslationService(model, 10, worker_target=counting_worker)
    assert service._process is None
    try:
        first = service.translate('  raw\n text 100 ')
        process = service._process
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(service.translate, [f'raw {i}' for i in range(8)]))
        assert (model / 'loads').read_text().splitlines() == ['loaded']
        assert first.source_text == '  raw\n text 100 '
        assert [result.source_text for result in results] == [f'raw {i}' for i in range(8)]
        assert all(result.model_sha256 == first.model_sha256 for result in results)
        assert service._process is process and process.is_alive()
    finally:
        service.close()
    assert service._process is None and service._connection is None
    with pytest.raises(ValueError):
        process.is_alive()
    with pytest.raises(TranslationUnavailable):
        service.translate('closed')
    service.close()


@pytest.mark.parametrize('text,error', [
    ('hang', TranslationTimeout), ('crash', TranslationFailed), ('failed', TranslationFailed),
    ('unavailable', TranslationUnavailable), ('mismatch', TranslationFailed),
])
def test_failure_reaps_before_rebuild_and_removes_job_text(tmp_path, monkeypatch, text, error):
    service = WarmTranslationService(tmp_path, 10, worker_target=counting_worker)
    directories = []
    original = service._run_worker

    def observe(directory):
        directories.append(directory)
        original(directory)

    monkeypatch.setattr(service, '_run_worker', observe)
    try:
        service.translate('before')
        old = service._process
        service.timeout_seconds = 0.15 if text == 'hang' else 10
        with pytest.raises(error):
            service.translate(text)
        assert service._process is None and service._connection is None
        with pytest.raises(ValueError):
            old.is_alive()
        service.timeout_seconds = 10
        assert service.translate('after').source_text == 'after'
        assert (tmp_path / 'loads').read_text().splitlines() == ['loaded', 'loaded']
        assert all(not directory.exists() for directory in directories)
    finally:
        service.close()


@pytest.mark.parametrize('text', ['malformed', 'oversize', 'wrong_type', 'missing'])
def test_invalid_native_output_retires_worker_and_removes_temporary_input(tmp_path, text):
    service = WarmTranslationService(tmp_path, 10, worker_target=invalid_worker)
    try:
        with pytest.raises(TranslationFailed):
            service.translate(text)
        assert service._process is None and service._connection is None
        assert all(not Path(job).exists() for job in (tmp_path / 'jobs').read_text().splitlines())
    finally:
        service.close()


@pytest.mark.parametrize('target', [wrong_ack_worker, oversized_ack_worker])
def test_acknowledgements_are_bounded_and_bound_to_the_exact_job(tmp_path, target):
    service = WarmTranslationService(tmp_path, 10, worker_target=target)
    try:
        with pytest.raises(TranslationFailed):
            service.translate('raw')
        assert service._process is None and service._connection is None
    finally:
        service.close()


def test_api_shared_lazy_service_shutdown_and_one_shot_escape_hatch(tmp_path, monkeypatch):
    services = []

    def factory(model_path, timeout):
        service = WarmTranslationService(model_path, timeout, worker_target=counting_worker)
        services.append(service)
        return service

    monkeypatch.setattr(settings, 'translation_model_path', tmp_path)
    monkeypatch.setattr(settings, 'translation_reuse_worker', True)
    monkeypatch.setattr('lecture_copilot.main.WarmTranslationService', factory)
    for _ in range(2):
        with TestClient(app) as client:
            service = services[-1]
            assert service._process is None
            for text in ['one', 'two']:
                response = client.post('/api/v1/translation/translate', json={'text': text})
                assert response.status_code == 200
                assert response.json()['source_text'] == text
                assert response.headers['cache-control'] == 'no-store'
            process = service._process
        assert app.state.translation_service is None
        assert service._process is None
        with pytest.raises(ValueError):
            process.is_alive()
    assert (tmp_path / 'loads').read_text().splitlines() == ['loaded', 'loaded']
    monkeypatch.setattr(settings, 'translation_reuse_worker', False)
    with TestClient(app):
        assert type(app.state.translation_service) is IsolatedTranslationService
    assert TestClient(app).post('/api/v1/translation/translate', json={'text': 'raw'}).status_code == 503


def test_unreaped_process_prevents_new_worker(tmp_path):
    class Stuck:
        def is_alive(self):
            return True

        def join(self, timeout):
            pass

        def terminate(self):
            pass

        def kill(self):
            pass

    service = WarmTranslationService(tmp_path)
    stuck = Stuck()
    service._process = stuck
    with pytest.raises(TranslationFailed, match='reaped'):
        service._discard_worker()
    assert service._process is stuck and service._connection is None
    with pytest.raises(TranslationFailed, match='reaped'):
        service._start_worker()
    service._process = None
    service.close()


def test_shutdown_closes_both_services_even_when_translation_cleanup_fails(monkeypatch):
    closed = []
    class Translation:
        def __init__(self, *args):
            pass
        def close(self):
            closed.append('translation')
            raise RuntimeError('cleanup failed')
    class ASR:
        def __init__(self, *args):
            pass
        def close(self):
            closed.append('asr')
    monkeypatch.setattr(settings, 'asr_reuse_worker', True)
    monkeypatch.setattr(settings, 'translation_reuse_worker', True)
    monkeypatch.setattr('lecture_copilot.main.WarmTranslationService', Translation)
    monkeypatch.setattr('lecture_copilot.main.WarmTranscriptionService', ASR)
    with pytest.raises(RuntimeError, match='cleanup failed'), TestClient(app):
        pass
    assert closed == ['translation', 'asr']
    assert app.state.translation_service is None and app.state.transcription_service is None


def test_interrupt_reaps_worker_before_temporary_cleanup(tmp_path, monkeypatch):
    service = WarmTranslationService(tmp_path, 10, worker_target=counting_worker)
    service.translate('before')
    process = service._process
    directories = []
    def interrupted(directory):
        directories.append(directory)
        raise KeyboardInterrupt
    monkeypatch.setattr(service, '_run_worker', interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            service.translate('interrupted')
        assert service._process is None and service._connection is None
        with pytest.raises(ValueError):
            process.is_alive()
        assert all(not directory.exists() for directory in directories)
    finally:
        service.close()


@pytest.mark.skipif(
    not os.environ.get('LECTURE_COPILOT_TRANSLATION_SMOKE_MODEL'), reason='Optional native local model'
)
def test_real_native_translator_reuses_loaded_weights():
    model = Path(os.environ['LECTURE_COPILOT_TRANSLATION_SMOKE_MODEL'])
    service = WarmTranslationService(model)
    text = 'Revenue increased from 100 to 120 dollars. No increase in costs was reported.'
    try:
        first = service.translate(text)
        process = service._process
        second = service.translate(text)
        assert service._process is process and process.is_alive()
        assert first.source_text == second.source_text == text
        assert first.source_sha256 == second.source_sha256
        assert first.model_sha256 == second.model_sha256
        assert first.tokenizer_sha256 == second.tokenizer_sha256
        assert first.translated_text.strip() and second.translated_text.strip()
    finally:
        service.close()

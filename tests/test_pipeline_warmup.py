import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable
from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import process_job, serve_worker, serve_text_formal_worker
from lecture_copilot.classroom_benchmark import wav_chunk
from lecture_copilot.config import Settings, settings
from lecture_copilot.main import app


class WarmProvider:
    def __init__(self, model_path):
        self.root = model_path
        with (model_path / 'loads').open('a') as f:
            f.write('load\n')

    def warmup(self):
        with (self.root / 'warms').open('a') as f:
            f.write('warm\n')
        if (self.root / 'hang').exists():
            time.sleep(60)
        if (self.root / 'fail').exists():
            raise RuntimeError('PRIVATE MODEL DETAILS')

    def transcribe(self, audio, source, duration, language):
        return TranscriptionResult(source=source, engine='fixture', model_name='fixture',
            language='en', duration_seconds=duration, inference_seconds=.01,
            segments=[], raw_text='')


def warm_worker(connection, model_path):
    serve_worker(connection, model_path, WarmProvider)


def malformed_worker(connection, model_path):
    job = json.loads(connection.recv_bytes(2048))
    (Path(job['directory']) / 'result.json').write_text(
        json.dumps({'warmup': 'ready', 'raw_text': 'PRIVATE'}))
    connection.send_bytes(job['request_id'].encode('ascii'))
    connection.close()


def test_configuration_requires_reusable_models_and_keeps_experiments_explicit():
    assert Settings(_env_file=None).enable_pipeline_startup_warmup is False
    assert Settings(_env_file=None).enable_formal_text_decode is False
    for fields in ({}, {'asr_model_path': 'asr'},
                   {'asr_model_path': 'asr', 'translation_model_path': 'mt', 'asr_reuse_worker': False},
                   {'asr_model_path': 'asr', 'translation_model_path': 'mt', 'translation_reuse_worker': False}):
        with pytest.raises(ValueError, match='pipeline warmup requires'):
            Settings(_env_file=None, enable_pipeline_startup_warmup=True, **fields)
    with pytest.raises(ValueError, match='text decoding requires'):
        Settings(_env_file=None, enable_formal_text_decode=True, asr_reuse_worker=False)
    value = Settings(_env_file=None, enable_pipeline_startup_warmup=True,
                     asr_model_path='asr', translation_model_path='mt')
    assert value.enable_pipeline_startup_warmup


def test_synthetic_native_warmup_cannot_be_skipped_by_vad_or_export_speech():
    import numpy as np
    consumed = []
    def transcribe(samples, **options):
        assert samples.shape == (48000,) and samples.dtype == np.float32
        assert not np.any(samples)
        assert options['vad_filter'] is False and options['max_new_tokens'] == 1
        assert options['condition_on_previous_text'] is False
        def segments():
            consumed.append('native decoder ran')
            yield SimpleNamespace(text='synthetic hallucination must not escape')
        return segments(), None
    provider = object.__new__(FasterWhisperProvider)
    provider.model = SimpleNamespace(transcribe=transcribe)
    assert provider.warmup() is None
    assert consumed == ['native decoder ran']


def test_warmup_job_cannot_mix_user_audio_or_course_context(tmp_path):
    calls = []
    provider = SimpleNamespace(warmup=lambda: calls.append('warm'))
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'operation': 'warmup', 'source': 'PRIVATE'}))
    with pytest.raises(ValueError):
        process_job(tmp_path, provider)
    assert calls == []
    manifest.write_text(json.dumps({'operation': 'warmup'}))
    assert json.loads(process_job(tmp_path, provider)) == {'warmup': 'ready'}
    assert calls == ['warm']


def test_actual_spawn_warms_same_worker_reuses_weights_and_removes_job_files(tmp_path):
    service = WarmTranscriptionService(tmp_path, 10, worker_target=warm_worker)
    directories = []
    run = service._run_worker
    def tracked(directory):
        directories.append(directory)
        run(directory)
    service._run_worker = tracked
    try:
        service.warmup()
        process = service._process
        source = wav_chunk(b'\0\0' * 48000)
        result = service.transcribe('source.wav', source, 'en')
        assert service._process is process and result.raw_text == ''
        assert (tmp_path / 'loads').read_text().splitlines() == ['load']
        assert (tmp_path / 'warms').read_text().splitlines() == ['warm']
        assert all(not directory.exists() for directory in directories)
    finally:
        service.close()
    with pytest.raises(ASRUnavailable):
        service.warmup()


@pytest.mark.parametrize('failure', ['fail', 'hang', 'malformed'])
def test_warmup_failure_timeout_and_untrusted_receipt_discard_worker(tmp_path, failure):
    if failure != 'malformed':
        (tmp_path / failure).touch()
    target = malformed_worker if failure == 'malformed' else warm_worker
    service = WarmTranscriptionService(tmp_path, .5 if failure == 'hang' else 10,
                                       worker_target=target)
    try:
        with pytest.raises((ASRFailed, ASRTimeout)) as error:
            service.warmup()
        assert 'PRIVATE' not in str(error.value)
        assert service._process is None and service._connection is None
    finally:
        service.close()


@pytest.mark.parametrize('fail', [None, 'asr', 'mt', 'preview'])
def test_startup_waits_for_all_native_workers_and_cleans_every_failure(monkeypatch, fail):
    events = []
    class Service:
        def __init__(self, label):
            self.label = label
        def close(self):
            events.append('close-' + self.label)
        def warmup(self, **kwargs):
            events.append(('warm', self.label, kwargs))
            if fail == self.label:
                raise ASRFailed('fixture failure')
        def translate(self, text):
            assert text == 'Hello.'
            self.warmup()
    def asr(*args, **kwargs):
        assert kwargs == {'worker_target': serve_text_formal_worker}
        return Service('asr')
    monkeypatch.setattr(settings, 'enable_pipeline_startup_warmup', True)
    monkeypatch.setattr(settings, 'enable_formal_text_decode', True)
    monkeypatch.setattr(settings, 'enable_live_preview', True)
    monkeypatch.setattr(settings, 'asr_reuse_worker', True)
    monkeypatch.setattr(settings, 'translation_reuse_worker', True)
    monkeypatch.setattr('lecture_copilot.main.WarmTranscriptionService', asr)
    monkeypatch.setattr('lecture_copilot.main.WarmTranslationService', lambda *a: Service('mt'))
    monkeypatch.setattr('lecture_copilot.main.PreviewRuntime', lambda *a: Service('preview'))
    if fail:
        with pytest.raises(ASRFailed):
            with TestClient(app):
                pytest.fail('startup failure must not reach readiness')
    else:
        with TestClient(app) as client:
            assert client.get('/api/v1/health').status_code == 200
            assert events == [('warm', 'asr', {}), ('warm', 'mt', {}),
                              ('warm', 'preview', {'native': True})]
    assert events[-3:] == ['close-preview', 'close-mt', 'close-asr']
    assert app.state.transcription_service is None and app.state.preview_runtime is None

"""Explicit real-model preview isolation; local HTTP contract, not browser endurance."""
import hashlib
import os
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.skipif(os.environ.get('RUN_NATIVE_PREVIEW_TEST') != '1',
                    reason='Explicit licensed local WAV and server models required')
def test_native_preview_is_ephemeral_and_stable_workers_keep_source(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
    from lecture_copilot.config import settings
    from lecture_copilot.main import app

    audio = os.environ.get('NATIVE_PREVIEW_AUDIO')
    assert audio and Path(audio).is_file() and settings.asr_model_path and settings.translation_model_path
    monkeypatch.setattr(settings, 'enable_live_preview', True)
    monkeypatch.setattr(settings, 'session_database_path', tmp_path/'sessions.sqlite3')
    monkeypatch.setattr(settings, 'course_database_path', tmp_path/'courses.sqlite3')
    with open_audio(audio) as stream:
        assert stream.getnframes() >= 240000
        pcm = stream.readframes(240000)
    identifier = str(uuid4())
    base = f'/api/v1/captures/{identifier}'
    with TestClient(app) as client:
        for end in (3,6,9):
            content = wav_chunk(pcm[:end*32000])
            response = client.post('/api/v1/audio/preview?translate=true', content=content,
                                   headers={'Content-Type':'audio/wav'})
            assert response.status_code == 200
            value = response.json()
            assert value['stable'] is False and value['translation_status'] == 'completed'
            assert value['transcription']['source']['sha256'] == hashlib.sha256(content).hexdigest()
            assert value['translation']['source_text'] == value['transcription']['raw_text']
        assert not settings.session_database_path.exists()
        assert client.post('/api/v1/captures',json={'capture_id':identifier,'title':'Native isolation'}).status_code == 200
        assert client.post(base+'/live-plan',json={'language':'en','translate_chinese':True,'summarize_chinese':False}).status_code == 200
        content=wav_chunk(pcm)
        assert client.put(base+'/chunks/0',content=content,headers={'Content-Type':'audio/wav'}).status_code == 200
        raw=client.post(base+'/chunks/0/transcript',json={'language':'en'})
        assert raw.status_code == 200
        assert raw.json()['result']['source']['sha256'] == hashlib.sha256(content).hexdigest()
        assert app.state.preview_runtime.asr._process.pid != app.state.transcription_service._process.pid
        progress=client.get(base+'/progress?include_translation=true').json()
        assert progress['transcripts']['chunk_count'] == 1
        assert len(progress['transcripts']['completed']) == 1
    assert app.state.preview_runtime is None and app.state.transcription_service is None

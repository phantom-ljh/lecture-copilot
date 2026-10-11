"""Explicit local-model integration: durable API receipts, not browser/microphone."""
import hashlib
import os
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.skipif(os.environ.get('RUN_NATIVE_CLASSROOM_TEST') != '1',
                    reason='Explicit local audio/models required')
@pytest.mark.parametrize('network_mode', [False, True])
def test_real_models_open_capture_translation_close_reopen_and_cached_receipts(tmp_path, monkeypatch, network_mode):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
    from lecture_copilot.config import settings
    from lecture_copilot.main import app

    audio_path = os.environ.get('NATIVE_CLASSROOM_AUDIO')
    assert audio_path and Path(audio_path).is_file(), 'Explicit licensed local WAV required'
    assert settings.asr_model_path and settings.translation_model_path, 'Local models required'
    monkeypatch.setattr(settings, 'session_database_path', tmp_path / 'sessions.sqlite3')
    monkeypatch.setattr(settings, 'course_database_path', tmp_path / 'courses.sqlite3')
    origin, token = 'https://native.classroom.example', 'native01' * 8
    monkeypatch.setattr(settings, 'network_origin', origin if network_mode else None)
    monkeypatch.setattr(settings, 'network_access_token', SecretStr(token) if network_mode else None)
    client_options = {'base_url': origin, 'headers': {'Origin': origin}} if network_mode else {}

    def authenticate(client):
        if network_mode:
            assert client.get('/ui/config').status_code == 401
            response = client.post('/network/login', data={'token': token}, follow_redirects=False)
            assert response.status_code == 303
            assert 'Secure' in response.headers['set-cookie']
    with open_audio(audio_path) as audio:
        assert audio.getnframes() >= 480000, 'At least thirty seconds required'
        blocks = [wav_chunk(audio.readframes(240000)) for _ in range(2)]
    identifier = str(uuid4())
    base = f'/api/v1/captures/{identifier}'
    receipts = []

    def checked(response):
        assert response.status_code == 200, 'Native capture request failed'
        assert response.headers['cache-control'] == 'no-store'
        return response.json()

    with TestClient(app, **client_options) as client:
        authenticate(client)
        checked(client.post('/api/v1/captures', json={
            'capture_id': identifier, 'title': 'Explicit native local test'}))
        checked(client.post(base + '/live-plan', json={
            'language': 'en', 'translate_chinese': True, 'summarize_chinese': False}))
        for sequence, data in enumerate(blocks):
            saved = checked(client.put(base + f'/chunks/{sequence}', content=data,
                                       headers={'content-type': 'audio/wav'}))
            assert saved['state'] == 'open'
            raw = checked(client.post(base + f'/chunks/{sequence}/transcript', json={'language': 'en'}))
            assert raw['result']['engine'] == 'faster-whisper'
            assert raw['result']['source']['sha256'] == hashlib.sha256(data).hexdigest()
            translated = checked(client.post(base + f'/chunks/{sequence}/translation', json={
                'language': 'en', 'source_transcript_sha256': raw['result_sha256']}))
            matching = translated['result']['source_text'] == raw['result']['raw_text']
            assert matching, 'Translation source mismatch'
            assert translated['result']['engine'] == 'ctranslate2-marian'
            assert bool(translated['result']['translated_text'].strip()), 'Empty native translation'
            receipts.append((raw['result_sha256'], translated['translation_sha256']))
        progress = checked(client.get(base + '/progress?include_translation=true'))
        assert [item['result_sha256'] for item in progress['transcripts']['completed']] == [r[0] for r in receipts]
        assert [item['translation_sha256'] for item in progress['translations']['entries']] == [r[1] for r in receipts]
        closed = checked(client.post(base + '/close', json={'expected_chunks': 2, 'state': 'completed'}))
        assert closed['total_samples'] == 480000
        assert checked(client.get(base + '/translations/export?language=en'))['counts']['completed'] == 2
    assert app.state.transcription_service is None and app.state.translation_service is None
    with TestClient(app, **client_options) as client:
        authenticate(client)
        assert checked(client.get(base))['state'] == 'completed'
        for sequence, (raw_sha, translated_sha) in enumerate(receipts):
            raw = checked(client.post(base + f'/chunks/{sequence}/transcript', json={'language': 'en'}))
            translated = checked(client.post(base + f'/chunks/{sequence}/translation', json={
                'language': 'en', 'source_transcript_sha256': raw_sha}))
            assert raw['result_sha256'] == raw_sha
            assert translated['translation_sha256'] == translated_sha
        # Cached POSTs must not launch a new model worker after reopening.
        assert app.state.transcription_service._process is None
        assert app.state.translation_service._process is None

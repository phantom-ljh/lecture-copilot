import hashlib
import json
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import get_preview_runtime
from lecture_copilot.capture.preview import PreviewRuntime
from lecture_copilot.capture.preview_audio_buffer import (
    AUDIO_BUFFER_SECONDS,
    PreviewAudioBuffer,
    PreviewBaseMissing,
    canonical_wav,
)
from lecture_copilot.config import settings
from lecture_copilot.main import app


def digest(content):
    return hashlib.sha256(content).hexdigest()


def block(number):
    return number.to_bytes(2, 'little') * 48000


def test_growing_and_rolling_windows_reconstruct_exactly_with_one_buffer():
    buffer = PreviewAudioBuffer()
    pcm = [block(n) for n in range(1, 6)]
    previous = None
    for index in range(5):
        start = max(0, index - 2) * 48000
        expected = canonical_wav(b''.join(pcm[max(0, index - 2):index + 1]))
        uploaded = canonical_wav(pcm[index])
        actual = buffer.prepare(uploaded, start, 'one', digest(expected),
                                digest(previous) if previous else None,
                                index * 48000 if previous else None)
        assert actual == expected
        assert buffer.window.content == expected
        assert len(buffer.window.content) <= 288044
        previous = actual


@pytest.mark.parametrize('damage', ['session', 'base', 'end', 'expired', 'evicted'])
def test_unknown_delta_base_is_rejected_without_guessing(monkeypatch, damage):
    from lecture_copilot.capture import preview_audio_buffer as module

    clock = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    buffer = PreviewAudioBuffer()
    first = canonical_wav(block(1))
    buffer.prepare(first, 0, 'one', digest(first))
    if damage == 'expired':
        clock[0] += AUDIO_BUFFER_SECONDS
    if damage == 'evicted':
        buffer.prepare(first, 0, 'other', digest(first))
    with pytest.raises(PreviewBaseMissing):
        buffer.prepare(canonical_wav(block(2)), 0, 'wrong' if damage == 'session' else 'one',
                       digest(canonical_wav(block(1) + block(2))),
                       'f' * 64 if damage == 'base' else digest(first),
                       96000 if damage == 'end' else 48000)


def test_corrupt_reconstruction_never_poisoned_base_and_full_retry_is_safe():
    buffer = PreviewAudioBuffer()
    first = canonical_wav(block(1))
    buffer.prepare(first, 0, 'one', digest(first))
    with pytest.raises(ValueError, match='checksum'):
        buffer.prepare(canonical_wav(block(2)), 0, 'one', 'f' * 64, digest(first), 48000)
    assert buffer.window.content == first
    full = canonical_wav(block(1) + block(2))
    assert buffer.prepare(full, 0, 'one', digest(full)) == full
    buffer.clear()
    assert buffer.window is None


@pytest.mark.parametrize('start,delta_end', [(48000,48000),(-1,48000),(0,None)])
def test_bad_ranges_or_partial_binding_fail_before_reconstruction(start, delta_end):
    buffer = PreviewAudioBuffer()
    first = canonical_wav(block(1))
    buffer.prepare(first, 0, 'one', digest(first))
    with pytest.raises(ValueError):
        buffer.prepare(first, start, 'one', digest(first), digest(first), delta_end)
    assert buffer.window.content == first


@pytest.mark.parametrize("stream", [False, True])
def test_api_delta_source_binding_and_conflict_never_writes_archive(monkeypatch, tmp_path, stream):
    value = object.__new__(PreviewRuntime)
    value.asr, value.translator = FakeASR(), FakeTranslator()
    value._slot = threading.BoundedSemaphore(1)
    monkeypatch.setitem(app.dependency_overrides, get_preview_runtime, lambda: value)
    monkeypatch.setattr(settings, 'session_database_path', tmp_path / 'archive.sqlite3')
    session = str(uuid4())
    first = canonical_wav(block(1))
    full = canonical_wav(block(1) + block(2))
    params = {'preview_session': session, 'window_sha256': digest(first), 'stream': str(stream).lower()}
    with TestClient(app) as client:
        response = client.post('/api/v1/audio/preview', params=params, content=first,
                               headers={'Content-Type': 'audio/wav'})
        assert response.status_code == 200
        params.update(window_sha256=digest(full), base_sha256=digest(first), delta_start_sample=48000)
        response = client.post('/api/v1/audio/preview', params=params, content=canonical_wav(block(2)),
                               headers={'Content-Type': 'audio/wav'})
        assert response.status_code == 200
        payload = (json.loads(response.text.splitlines()[-1])['value']
                 if stream else response.json())
        assert payload['transcription']['source']['sha256'] == digest(full)
        assert payload['sample_count'] == 96000
        calls = len(value.asr.calls)
        params['base_sha256'] = 'f' * 64
        response = client.post('/api/v1/audio/preview', params=params, content=first,
                               headers={'Content-Type': 'audio/wav'})
        assert response.status_code == 409 and len(value.asr.calls) == calls
        assert response.headers['cache-control'] == 'no-store'
        assert 'Different' not in response.text
        assert not (tmp_path / 'archive.sqlite3').exists()


def test_one_hour_worklet_shape_reconstructs_960_windows_exactly(monkeypatch):
    from lecture_copilot.capture import preview_audio_buffer as module

    clock = [0.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    buffer = PreviewAudioBuffer()
    full_bytes = delta_bytes = checked = 0
    for cycle in range(240):
        previous = None
        pcm = [block(cycle * 5 + n + 1) for n in range(4)]
        for index in range(4):
            start = cycle * 240000 + max(0, index - 2) * 48000
            end = cycle * 240000 + (index + 1) * 48000
            expected = canonical_wav(b''.join(pcm[max(0, index - 2):index + 1]))
            upload = canonical_wav(pcm[index])
            clock[0] = end / 16000
            actual = buffer.prepare(upload, start, 'one-hour', digest(expected),
                                    digest(previous) if previous else None,
                                    end - 48000 if previous else None)
            assert actual == expected and len(buffer.window.content) <= 288044
            full_bytes += len(expected)
            delta_bytes += len(upload)
            checked += 1
            previous = actual
    assert checked == 960 and full_bytes == 207402240 and delta_bytes == 92202240

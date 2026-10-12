import hashlib
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import get_preview_runtime
from lecture_copilot.capture.preview import PreviewRuntime
from lecture_copilot.config import settings
from lecture_copilot.main import app


def runtime():
    value = object.__new__(PreviewRuntime)
    value.asr, value.translator = FakeASR(), FakeTranslator()
    value._slot = threading.BoundedSemaphore(1)
    return value


def transcribe(value, content, start=0, session='one'):
    value.prepare_audio(content, start, session,
                        hashlib.sha256(content).hexdigest() if session else None, None, None)
    return value.transcribe(content, start)


def test_exact_retry_skips_model_and_returns_independent_result(monkeypatch):
    value = runtime()
    content = wav(48000)
    first = transcribe(value, content)
    assert not first.transcription_reused
    first.transcription.segments[0].text = 'mutated'
    second = transcribe(value, content)
    assert second.transcription_reused
    assert second.transcription.raw_text == second.transcription.segments[0].text
    assert len(value.asr.calls) == 1
    assert value.translate(second, True).transcription_reused


@pytest.mark.parametrize('change', ['audio', 'start', 'session', 'provider', 'expired', 'no_session'])
def test_cache_never_reuses_changed_or_expired_request(monkeypatch, change):
    from lecture_copilot.capture import preview as module
    clock = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    value = runtime()
    content = wav(48000)
    transcribe(value, content)
    original = value.asr
    if change == 'audio':
        content = content[:-2] + b'\x01\x00'
    if change == 'provider':
        value.asr = FakeASR()
    if change == 'expired':
        clock[0] += 6
    second = transcribe(value, content, start=48000 if change == 'start' else 0,
                        session=None if change == 'no_session' else 'other' if change == 'session' else 'one')
    assert not second.transcription_reused
    assert len(original.calls) == (1 if change == 'provider' else 2)


def test_reuse_does_not_extend_expiry(monkeypatch):
    from lecture_copilot.capture import preview as module
    clock = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    value = runtime()
    content = wav(48000)
    transcribe(value, content)
    clock[0] += 5
    assert transcribe(value, content).transcription_reused
    clock[0] += 1
    assert not transcribe(value, content).transcription_reused
    assert len(value.asr.calls) == 2


def test_cached_alignment_recomputes_agreement_and_close_clears_state():
    from test_word_agreement import raw

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    from lecture_copilot.translation.models import text_hash
    value = runtime()
    class Aligned(FakeASR):
        def transcribe(self, filename, content, language):
            super().transcribe(filename, content, language)
            return raw()
        def close(self):
            pass
    value.asr = Aligned()
    value.translator.close = lambda: None
    value.agreement_enabled = True
    value.agreement_tracker = WordAgreementTracker()
    content = wav(48000)
    first = transcribe(value, content)
    value.prepare_audio(content, 0, 'one', hashlib.sha256(content).hexdigest(), None, None,
                        first.transcription.source.sha256, text_hash(first.transcription.raw_text))
    second = value.transcribe(content, 0)
    assert second.transcription_reused
    # A repeated window did not advance, so reuse must not confirm new words.
    assert second.agreement.matched_word_count == 0
    assert second.agreement.previous_source_sha256 is None
    value.close()
    assert value._asr_cache is None
    assert value.agreement_tracker.previous is None


def test_oversized_output_and_invalid_source_never_enter_cache(monkeypatch):
    from lecture_copilot.capture import preview as module
    value = runtime()
    monkeypatch.setattr(module, 'MAX_ASR_CACHE_BYTES', 1)
    for _ in range(2):
        assert not transcribe(value, wav(48000)).transcription_reused
    assert value._asr_cache is None
    class Wrong(FakeASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            result.source.sha256 = 'f'*64
            return result
    value.asr = Wrong()
    with pytest.raises(ValueError):
        transcribe(value, wav(48000))
    assert value._asr_cache is None


@pytest.mark.parametrize('stream', [False, True])
def test_api_repeated_complete_audio_reuses_asr_without_archive(monkeypatch, tmp_path, stream):
    import json
    value = runtime()
    monkeypatch.setitem(app.dependency_overrides, get_preview_runtime, lambda: value)
    monkeypatch.setattr(settings, 'session_database_path', tmp_path/'archive.sqlite3')
    content = wav(48000)
    params = {'preview_session': str(uuid4()), 'window_sha256': hashlib.sha256(content).hexdigest(),
              'stream': stream, 'translate': True}
    with TestClient(app) as client:
        for reused in (False, True):
            response = client.post('/api/v1/audio/preview', params=params, content=content,
                                   headers={'Content-Type': 'audio/wav'})
            assert response.status_code == 200
            frames = [json.loads(line)['value'] for line in response.text.splitlines()] if stream else [response.json()]
            assert all(frame['transcription_reused'] is reused for frame in frames)
    assert len(value.asr.calls) == len(value.translator.calls) == 1
    assert not (tmp_path/'archive.sqlite3').exists()

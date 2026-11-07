"""Test-only native substitutes; real production routes and loopback TCP."""
import threading
import time

from test_capture_transcripts import FakeASR
from test_capture_translations import FakeTranslator

from lecture_copilot.api.preview import get_preview_runtime
from lecture_copilot.capture.preview import PreviewRuntime
from lecture_copilot.main import app


class ASR(FakeASR):
    def transcribe(self, *args):
        time.sleep(0.05)
        return super().transcribe(*args)


class Translator(FakeTranslator):
    def translate(self, text):
        time.sleep(0.3)
        return super().translate(text)


runtime = object.__new__(PreviewRuntime)
runtime.asr, runtime.translator = ASR(), Translator()
runtime._slot = threading.BoundedSemaphore(1)
app.dependency_overrides[get_preview_runtime] = lambda: runtime


@app.get('/test-preview-audit')
def audit():
    idle = runtime._slot.acquire(blocking=False)
    if idle:
        runtime._slot.release()
    return {'asr_calls': len(runtime.asr.calls), 'translation_calls': len(runtime.translator.calls),
            'preview_busy': not idle}


@app.post('/test-preview-reset-cache')
def reset_cache():
    runtime._translation_cache = None
    return {'cleared': True}

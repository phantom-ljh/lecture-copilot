"""Browser test host with a clearly synthetic recognition provider; never a shipped API."""
import threading

from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.models import TranscriptionResult, TranscriptSegment
from lecture_copilot.main import app

calls = []
lock = threading.Lock()


class SyntheticASR:
    def transcribe(self, filename, data, language):
        source, _ = inspect_audio(filename, data)
        with lock:
            calls.append({"filename": filename, "sha256": source.sha256, "language": language})
        duration = (len(data) - 44) / 32000
        text = " 原始中文 " if language == "zh" else " original <script>window.injected=1</script> speech "
        segments = [TranscriptSegment(start_seconds=i * duration / 101,
                                      end_seconds=(i + 1) * duration / 101, text=text)
                    for i in range(101)]
        if data[44:46] == b"\x00\x00":
            segments = []
        return TranscriptionResult(source=source, engine="synthetic-browser-test",
                                   model_name="fixture-not-real-ASR", language="en" if language == "auto" else language,
                                   duration_seconds=duration, inference_seconds=0,
                                   segments=segments, raw_text="".join(item.text for item in segments))


service = SyntheticASR()
app.dependency_overrides[get_transcription_service] = lambda: service


@app.get("/test-asr-calls")
def test_calls():
    with lock:
        return list(calls)

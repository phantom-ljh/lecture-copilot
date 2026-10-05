"""Browser test host with a clearly synthetic recognition provider; never a shipped API."""
import threading

from lecture_copilot.api.summaries import get_summary_service
from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.asr.audio import inspect_audio
from lecture_copilot.asr.models import TranscriptionResult, TranscriptSegment
from lecture_copilot.main import app
from lecture_copilot.summaries.models import SummaryOutput
from lecture_copilot.translation.models import TranslationResult, text_hash

calls = []
lock = threading.Lock()


class SyntheticASR:
    def transcribe(self, filename, data, language, *, decoding_hints=None):
        source, _ = inspect_audio(filename, data)
        with lock:
            calls.append({"filename": filename, "sha256": source.sha256, "language": language, "decoding_hints": decoding_hints.model_dump(mode="json") if decoding_hints else None})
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
                                   segments=segments, raw_text="".join(item.text for item in segments), decoding_hints=decoding_hints)


service = SyntheticASR()
app.dependency_overrides[get_transcription_service] = lambda: service


@app.get("/test-asr-calls")
def test_calls():
    with lock:
        return list(calls)


translation_calls = []


class SyntheticTranslator:
    def translate(self, text):
        with lock:
            translation_calls.append(text)
        parts = [text[i:i + 400] for i in range(0, len(text), 400)]
        return TranslationResult(source_text=text, source_sha256=text_hash(text),
            translated_text='\n'.join('测试中文译文 7' for _ in parts),
            chunks=[{'source_text': part, 'translated_text': '测试中文译文 7'} for part in parts],
            engine_version='synthetic-browser-fixture', model_sha256='a' * 64,
            tokenizer_sha256='b' * 64, inference_seconds=0)


app.dependency_overrides[get_translation_service] = lambda: SyntheticTranslator()


@app.get('/test-translation-calls')
def test_translation_calls():
    with lock:
        return list(translation_calls)


summary_calls = []


class SyntheticSummary:
    def summarize(self, source):
        with lock:
            summary_calls.append({'capture_id': str(source.capture_id), 'end_sequence': source.end_sequence,
                                  'input_sha256': source.sha256})
        return SummaryOutput(input_sha256=source.sha256,
            draft={'points': [{'text': '测试中文归纳 <img src=x onerror="window.injected=1">',
                               'citations': [source.segments[0].id, source.segments[-1].id]
                               if len(source.segments) > 1 else [source.segments[0].id]}]},
            engine='synthetic-summary-browser', model_name='fixture-not-real-model',
            request_sha256=source.sha256, inference_seconds=0)


app.dependency_overrides[get_summary_service] = lambda: SyntheticSummary()


@app.get('/test-summary-calls')
def test_summary_calls():
    with lock:
        return list(summary_calls)

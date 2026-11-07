import json

import pytest
from test_capture import wav
from test_capture_transcripts import FakeASR
from test_preview_asr_cache import runtime, transcribe

from lecture_copilot.asr.audio import AudioError
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import process_job


def test_only_rolling_nine_second_request_carries_alignment_context():
    value = runtime()
    value.alignment_first = True
    calls = []

    class ASR(FakeASR):
        def transcribe(self, filename, content, language, **options):
            calls.append(options)
            return super().transcribe(filename, content, language)

    value.asr = ASR()
    transcribe(value, wav(48000), 0)
    transcribe(value, wav(96000), 0)
    transcribe(value, wav(144000), 0)
    transcribe(value, wav(144000), 48000)
    assert calls == [{}, {}, {}, {'preview_start_sample': 48000}]
    assert transcribe(value, wav(144000), 48000).transcription_reused
    assert len(calls) == 4


@pytest.mark.parametrize('service_type', [IsolatedTranscriptionService, WarmTranscriptionService])
@pytest.mark.parametrize('context', [None, 48000])
def test_private_context_survives_service_manifest_and_worker(tmp_path, service_type, context):
    content = wav(144000)
    calls = []

    class Provider:
        def transcribe(self, audio, source, duration, language, **options):
            calls.append(options)
            return FakeASR().transcribe(source.filename, content, language)

    class Service(service_type):
        def _run_worker(self, directory):
            manifest = json.loads((directory/'manifest.json').read_text())
            assert manifest.get('preview_start_sample') == context
            assert ('preview_start_sample' in manifest) == (context is not None)
            (directory/'result.json').write_text(process_job(directory, Provider()))

    value = Service(tmp_path)
    result = value.transcribe('preview.wav', content, 'en', preview_start_sample=context)
    assert calls == ([{}] if context is None else [{'preview_start_sample': context}])
    assert result.source.filename == 'preview.wav' and result.corrected_text is None
    value.close()


@pytest.mark.parametrize('start', [True, 0, -1, 115200000, '48000'])
def test_invalid_context_never_starts_worker(tmp_path, monkeypatch, start):
    service = IsolatedTranscriptionService(tmp_path)
    monkeypatch.setattr(service, '_run_worker', lambda *_: pytest.fail('worker started'))
    with pytest.raises(AudioError):
        service.transcribe('preview.wav', wav(144000), 'en', preview_start_sample=start)


@pytest.mark.parametrize('filename,language,count', [('other.wav', 'en', 144000),
    ('preview.wav', 'auto', 144000), ('preview.wav', 'en', 48000)])
def test_context_cannot_be_used_outside_rolling_preview(tmp_path, monkeypatch, filename, language, count):
    service = IsolatedTranscriptionService(tmp_path)
    monkeypatch.setattr(service, '_run_worker', lambda *_: pytest.fail('worker started'))
    with pytest.raises(AudioError):
        service.transcribe(filename, wav(count), language, preview_start_sample=48000)

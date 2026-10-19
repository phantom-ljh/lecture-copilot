import json
import time

import httpx
import pytest

from lecture_copilot.asr.models import ASRDecodeTiming
from lecture_copilot.capture.preview import PreviewResult
from lecture_copilot.classroom_benchmark import wav_chunk
from test_capture_transcripts import FakeASR
from tools.benchmark_live_capture import preview


@pytest.mark.parametrize('damage', [None, 'wrong_audio', 'wrong_model', 'wrong_policy', 'wrong_stage'])
def test_valid_english_survives_later_transport_failure_without_claiming_bilingual_success(damage):
    content = wav_chunk(b'\0\0' * 48000)
    raw = FakeASR().transcribe('preview.wav', content, 'en')
    raw.model_sha256 = 'f' * 64
    raw.decode_timing = ASRDecodeTiming(first_pass_seconds=0, text_token_decode=True)
    result = PreviewResult(start_sample=0, sample_count=48000, transcription=raw,
                           translation_status='not_requested', beam_size=3,
                           decoding_policy='temperature_zero').model_dump(mode='json')
    if damage == 'wrong_audio':
        result['transcription']['source']['sha256'] = 'b' * 64
    elif damage == 'wrong_model':
        result['transcription']['model_sha256'] = 'b' * 64
    elif damage == 'wrong_policy':
        result['decoding_policy'] = 'native_fallback'
    frame = {'event': 'completed' if damage == 'wrong_stage' else 'transcript', 'value': result}

    class BrokenStream(httpx.SyncByteStream):
        def __iter__(self):
            yield (json.dumps(frame) + '\n').encode()
            raise httpx.ReadTimeout('PRIVATE transport error')

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=BrokenStream()))
    with httpx.Client(transport=transport, base_url='http://localhost') as client:
        item, words = preview(client, b'\0\0' * 48000, 3, time.monotonic(), 'f' * 64, True, True)
    assert item['status'] == 'failed' and words is None
    assert item.get('english_source_binding_valid', False) == (damage is None)
    assert ('english_first_frame_seconds' in item) == (damage is None)
    assert 'bilingual_completed_seconds' not in item
    assert 'original text' not in json.dumps(item) and 'PRIVATE' not in json.dumps(item)

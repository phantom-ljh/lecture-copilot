import pytest
from pydantic import ValidationError

from lecture_copilot.asr.models import TranscriptionResult


def result(**fields):
    return TranscriptionResult(source={'filename': 'test.wav', 'size_bytes': 100,
        'sha256': 'a' * 64}, engine='fixture', model_name='fixture', language='en',
        duration_seconds=15, inference_seconds=5, segments=[
            {'start_seconds': 0, 'end_seconds': 1, 'text': ' original'}],
        raw_text=' original', **fields)


def test_legacy_result_without_diagnostics_remains_readable():
    assert result().decode_timing is None
    assert result(decode_timing={'first_pass_seconds': 5}).decode_timing.first_pass_seconds == 5


@pytest.mark.parametrize('timing', [
    {'first_pass_seconds': -1}, {'first_pass_seconds': float('nan')},
    {'first_pass_seconds': 6}, {'first_pass_seconds': 2, 'alignment_retry_seconds': 1},
])
def test_invalid_or_unbound_diagnostics_are_rejected(timing):
    with pytest.raises(ValidationError):
        result(decode_timing=timing)


def test_retry_diagnostics_preserve_original_speech_and_budget():
    recovery = {'original_segments': [{'start_seconds': 0, 'end_seconds': 17,
        'text': ' rejected original'}], 'original_raw_text': ' rejected original'}
    measured = result(timestamp_recovery=recovery, decode_timing={
        'first_pass_seconds': 2, 'alignment_retry_seconds': 3})
    assert measured.timestamp_recovery.original_raw_text == ' rejected original'
    assert measured.raw_text == ' original'
    with pytest.raises(ValidationError):
        result(timestamp_recovery=recovery, decode_timing={'first_pass_seconds': 2})
    with pytest.raises(ValidationError):
        result(timestamp_recovery=recovery, decode_timing={
            'first_pass_seconds': 2, 'alignment_retry_seconds': 4})

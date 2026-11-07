import importlib.util
import sys

import httpx
import pytest
from test_capture import wav


def test_failed_probe_receipt_keeps_status_without_private_url_or_response():
    request = httpx.Request('POST', 'http://localhost/private?token=SECRET')
    response = httpx.Response(504, request=request, text='PRIVATE model diagnostic')
    error = httpx.HTTPStatusError('SECRET', request=request, response=response)
    fields = module().failure_fields(error, 9)
    assert fields == {'status': 'failed', 'error_type': 'HTTPStatusError',
                      'failed_window_end_seconds': 9, 'http_status': 504}
    assert 'SECRET' not in str(fields) and 'PRIVATE' not in str(fields)


def module():
    spec = importlib.util.spec_from_file_location('preview_bench', 'tools/benchmark_preview_stream.py')
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


@pytest.mark.parametrize('case', ['existing', 'short', 'source'])
def test_probe_invalid_input_never_starts_server_or_overwrites_report(tmp_path, monkeypatch, case):
    value = module()
    output = tmp_path / 'result.json'
    if case == 'existing':
        output.write_text('KEEP')
    audio = tmp_path / 'input.wav'
    audio.write_bytes(wav(11 * 16000))
    monkeypatch.setattr(sys, 'argv', ['tool', '--audio', str(audio), '--output', str(output),
                                     '--asr-model', 'unused', '--translation-model', 'unused',
                                     '--source-id', 'bad id' if case == 'source' else 'example'])
    monkeypatch.setattr(value.subprocess, 'Popen', lambda *a, **k: pytest.fail('server started'))
    with pytest.raises(ValueError):
        value.main()
    assert output.read_text() == 'KEEP' if case == 'existing' else not output.exists()


def stages(raw, agreement=None, start=0):
    from test_capture_translations import FakeTranslator

    from lecture_copilot.capture.preview import PreviewResult
    first = PreviewResult(start_sample=start, sample_count=round(raw.duration_seconds * 16000),
                          transcription=raw, translation_status='not_requested', agreement=agreement)
    final = first.model_copy(update={'translation_status': 'completed' if raw.raw_text.strip() else 'empty',
                                    'translation': FakeTranslator().translate(raw.raw_text) if raw.raw_text.strip() else None})
    return [(1.0, {'event': 'transcript', 'value': first.model_dump()}),
            (1.2, {'event': 'completed', 'value': final.model_dump()})]


def test_probe_checks_acknowledged_prefix_and_saves_only_counts():
    from test_word_agreement import raw

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    from lecture_copilot.translation.models import text_hash
    value = module()
    server, client = WordAgreementTracker(), WordAgreementTracker()
    previous = None
    for seconds in (3, 6):
        current = raw(seconds)
        a = server.observe(current, 0, 'one', previous.source.sha256 if previous else None,
                           text_hash(previous.raw_text) if previous else None)
        result, metrics = value.inspect_frames(stages(current, a), wav(seconds*16000), 0,
                                              'one', client, previous, True)
        assert result == current
        assert metrics['matched_word_count'] == (0 if previous is None else 3)
        assert metrics['pending_word_count'] == (3 if previous is None else 0)
        assert current.raw_text not in str(metrics)
        previous = result


@pytest.mark.parametrize('damage', ['hash', 'start', 'stage', 'missing_words', 'invented_agreement', 'changed_frame'])
def test_probe_rejects_unbound_or_invented_agreement(damage):
    from test_word_agreement import raw

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    value = module()
    current = raw()
    tracker = WordAgreementTracker()
    a = tracker.observe(current, 0, 'one')
    parts = stages(current, a)
    if damage == 'hash':
        parts[1][1]['value']['transcription']['source']['sha256'] = 'f'*64
    if damage == 'start':
        parts = stages(current, a, start=48000)
    if damage == 'stage':
        parts.reverse()
    if damage == 'missing_words':
        for _, frame in parts:
            frame['value']['transcription']['words'] = None
            frame['value']['agreement'] = None
    if damage == 'invented_agreement':
        for _, frame in parts:
            frame['value']['agreement'].update(matched_word_count=1, consistent_prefix=' Revenue',
                pending_text=' increased today', previous_source_sha256='f'*64, previous_text_sha256='e'*64)
    if damage == 'changed_frame':
        parts[1][1]['value']['agreement']['previous_source_sha256'] = 'f'*64
        parts[1][1]['value']['agreement']['previous_text_sha256'] = 'e'*64
    with pytest.raises(ValueError):
        value.inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, True)


def test_probe_accepts_empty_translation_and_does_not_require_alignment_when_disabled():
    from test_capture_transcripts import FakeASR

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    current = FakeASR().transcribe('preview.wav', wav(48000), 'en')
    current.raw_text = ''
    current.segments = []
    parts = stages(current)
    parts[1][1]['value'].update(translation_status='empty', translation=None)
    _, metrics = module().inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, False)
    assert {k: metrics[k] for k in ('word_agreement_enabled', 'transcription_reused', 'decoding_policy', 'beam_size')} == {'word_agreement_enabled': False, 'transcription_reused': False, 'decoding_policy': 'native_fallback', 'beam_size': 5}
    assert metrics['native_asr_work_seconds'] == current.inference_seconds
    assert metrics['translation_result_inference_seconds'] is None


def test_probe_preserves_temperature_policy_and_rejects_stage_mismatch():
    from test_capture_transcripts import FakeASR

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    current = FakeASR().transcribe('preview.wav', wav(48000), 'en')
    parts = stages(current)
    for _, frame in parts:
        frame['value']['decoding_policy'] = 'temperature_zero'
    _, metrics = module().inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, False)
    assert metrics['decoding_policy'] == 'temperature_zero'
    parts[0][1]['value']['decoding_policy'] = 'native_fallback'
    with pytest.raises(ValueError, match='stage source mismatch'):
        module().inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, False)


def test_probe_rejects_beam_change_between_frames():
    from test_capture_transcripts import FakeASR

    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    parts = stages(FakeASR().transcribe('preview.wav', wav(48000), 'en'))
    parts[0][1]['value']['beam_size'] = 3
    with pytest.raises(ValueError, match='stage source mismatch'):
        module().inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, False)


def test_excerpt_seeks_and_rejects_missing_or_unbounded_ranges(tmp_path):
    from lecture_copilot.classroom_benchmark import wav_chunk
    value = module()
    pcm = b'\0\0'*(12*16000) + b'\1\0'*(12*16000)
    audio = tmp_path/'audio.wav'
    audio.write_bytes(wav_chunk(pcm))
    assert value.read_excerpt(audio, 0) == pcm[:12*32000]
    assert value.read_excerpt(audio, 12) == pcm[12*32000:]
    for offset in (-1, 13, 3589, 1.0, True):
        with pytest.raises(ValueError):
            value.read_excerpt(audio, offset)


def test_cached_asr_work_is_not_counted_as_current_native_inference():
    from test_capture_transcripts import FakeASR

    from lecture_copilot.asr.models import ASRDecodeTiming
    from lecture_copilot.capture.word_agreement import WordAgreementTracker
    current = FakeASR().transcribe('preview.wav', wav(48000), 'en')
    current.inference_seconds = 0.25
    current.decode_timing = ASRDecodeTiming(first_pass_seconds=0.25)
    parts = stages(current)
    for _, frame in parts:
        frame['value']['transcription_reused'] = True
    _, metrics = module().inspect_frames(parts, wav(48000), 0, 'one', WordAgreementTracker(), None, False)
    assert metrics['native_asr_work_seconds'] is None
    assert metrics['asr_result_inference_seconds'] == current.inference_seconds
    assert metrics['native_first_pass_seconds'] is None

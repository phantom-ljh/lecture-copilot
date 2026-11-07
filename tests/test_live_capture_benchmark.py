import importlib.util
import json
import sys

import httpx
import pytest

from lecture_copilot.classroom_benchmark import wav_chunk


def module():
    spec = importlib.util.spec_from_file_location('live_bench', 'tools/benchmark_live_capture.py')
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def test_replay_audio_is_bounded_and_seeks_exactly(tmp_path):
    value = module()
    pcm = b'\0\0' * 240000 + b'\1\0' * 240000
    path = tmp_path / 'audio.wav'
    path.write_bytes(wav_chunk(pcm))
    assert value.read_audio(path, 15, 15) == pcm[480000:]
    for offset, seconds in [(-1, 15), (16, 15), (0, 14), (0, 601), (True, 15), (3590, 15)]:
        with pytest.raises(ValueError):
            value.read_audio(path, offset, seconds)


def test_percentiles_do_not_invent_observations_for_skipped_requests():
    value = module()
    assert value.distribution([]) == {'count': 0, 'mean': None, 'p50': None, 'p95': None, 'max': None}
    assert value.distribution([3, 1, 2]) == {'count': 3, 'mean': 2, 'p50': 2, 'p95': 3, 'max': 3}


@pytest.mark.parametrize('status', [429, 504])
def test_preview_busy_and_failure_are_distinct_and_diagnostics_are_text_free(status):
    value = module()
    transport = httpx.MockTransport(lambda request: httpx.Response(status, text='PRIVATE CAPTION'))
    with httpx.Client(transport=transport, base_url='http://localhost') as client:
        item, words = value.preview(client, b'\0\0' * 48000, 3, value.time.monotonic(), 'f'*64, True)
    assert item['status'] == ('server_busy' if status == 429 else 'failed')
    assert item['http_status'] == status
    assert words is None and 'PRIVATE' not in json.dumps(item)
    assert 'bilingual_completed_seconds' not in item
    if status == 504:
        assert item['failed_request_seconds'] >= 0
    else:
        assert 'failed_request_seconds' not in item


def test_formal_failure_cannot_be_scored_as_empty_success():
    value = module()
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text='PRIVATE'))
    with httpx.Client(transport=transport, base_url='http://localhost') as client:
        item, words = value.formal(client, 'capture', 0, wav_chunk(b'\0\0' * 240000),
                                   value.time.monotonic(), 'f'*64)
    assert item['status'] == 'failed' and words is None
    assert 'transcript_sha256' not in item and 'PRIVATE' not in json.dumps(item)
    assert item['failed_request_seconds'] >= 0


def test_existing_report_is_not_overwritten_or_used_to_start_server(tmp_path, monkeypatch):
    value = module()
    output = tmp_path / 'report.json'
    output.write_text('KEEP')
    argv = ['tool']
    for name in ('audio', 'captions', 'caption-source', 'asr-model', 'translation-model'):
        argv.extend(['--' + name, 'unused'])
    argv.extend(['--output', str(output)])
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.setattr(value.subprocess, 'Popen', lambda *a, **kw: pytest.fail('server started'))
    with pytest.raises(ValueError):
        value.main()
    assert output.read_text() == 'KEEP'


def test_concurrent_preview_and_shared_lane_are_rejected_before_model_or_server(tmp_path, monkeypatch):
    value = module()
    argv = ['tool']
    for name in ('audio', 'captions', 'caption-source', 'asr-model', 'translation-model'):
        argv.extend(['--' + name, 'unused'])
    output = tmp_path / 'report.json'
    argv.extend(['--output', str(output), '--shared-asr-lane', '--allow-preview-during-formal'])
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.setattr(value, 'read_audio', lambda *a: pytest.fail('audio read before validation'))
    monkeypatch.setattr(value.subprocess, 'Popen', lambda *a, **kw: pytest.fail('server started'))
    with pytest.raises(ValueError, match='concurrent preview'):
        value.main()
    assert not output.exists()


@pytest.mark.parametrize('expected_hash,zero,status', [
    ('c' * 64, True, 'completed'),
    ('f' * 64, True, 'failed'),
    ('c' * 64, False, 'failed'),
])
def test_preview_requires_its_own_model_and_selected_policy(monkeypatch, expected_hash, zero, status):
    from types import SimpleNamespace
    value = module()
    raw = SimpleNamespace(model_sha256='c' * 64, language='en', raw_text='PRIVATE SPEECH',
                          decode_timing=SimpleNamespace(vad_policy='native'))
    metrics = {'native_text_token_decode': True, 'beam_size': 3, 'cpu_threads': 2,
               'decoding_policy': 'temperature_zero'}
    monkeypatch.setattr(value, 'inspect_frames', lambda *args: (raw, metrics))
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b'{}\n{}\n'))
    with httpx.Client(transport=transport, base_url='http://localhost') as client:
        item, words = value.preview(client, b'\0\0' * 48000, 3,
                                    value.time.monotonic(), expected_hash, True, zero)
    assert item['status'] == status
    assert words is None  # Overlapping live previews are never scored as formal chunks.
    assert ('transcript_sha256' in item) == (status == 'completed')
    assert 'PRIVATE SPEECH' not in json.dumps(item)


def test_full_hour_window_is_allowed_but_not_extended_or_offset():
    value = module()
    value.validate_replay_window(0, 3600)
    value.validate_replay_window(1800, 1800)
    for offset, seconds in [(0, 3615), (15, 3600), (0, 0), (False, 3600)]:
        with pytest.raises(ValueError):
            value.validate_replay_window(offset, seconds)

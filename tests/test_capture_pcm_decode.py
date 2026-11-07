import io
import shutil
import struct
import subprocess
import wave

import pytest

from lecture_copilot.asr.audio import ASRUnavailable, AudioError, _copy_capture_pcm, decode_audio
from lecture_copilot.classroom_benchmark import wav_chunk


@pytest.mark.parametrize('samples', [1, 4000, 160000, 240000, 480000, 4800000])
def test_exact_capture_layout_is_copied_without_subprocess(tmp_path, monkeypatch, samples):
    source, destination = tmp_path / 'capture.wav', tmp_path / 'normalized.wav'
    data = wav_chunk(struct.pack('<h', -32768) * samples)
    source.write_bytes(data)
    monkeypatch.setattr('lecture_copilot.asr.audio.shutil.which', lambda _: None)
    monkeypatch.setattr('lecture_copilot.asr.audio.subprocess.run', lambda *a, **k: pytest.fail('unexpected FFmpeg'))
    assert decode_audio(source, destination, 'wav') == samples / 16000
    assert destination.read_bytes() == data and source.read_bytes() == data


@pytest.mark.parametrize('offset,value', [(4, 0), (16, 18), (20, 3), (22, 2), (24, 8000),
    (28, 16000), (32, 4), (34, 8), (40, 3)])
def test_noncanonical_header_retains_decoder_requirement(tmp_path, monkeypatch, offset, value):
    data = bytearray(wav_chunk(b'\0\0' * 4000))
    struct.pack_into('<I' if offset in (4, 16, 24, 28, 40) else '<H', data, offset, value)
    source, destination = tmp_path / 'test.wav', tmp_path / 'out.wav'
    source.write_bytes(data)
    assert _copy_capture_pcm(source, destination) is None
    assert not destination.exists()
    monkeypatch.setattr('lecture_copilot.asr.audio.shutil.which', lambda _: None)
    with pytest.raises(ASRUnavailable):
        decode_audio(source, destination, 'wav')


@pytest.mark.parametrize('change', [lambda d: d[:-1], lambda d: d + b'extra',
    lambda d: wav_chunk(b'\0\0' * (301 * 16000)), lambda d: wav_chunk(b'')])
def test_physical_length_empty_and_duration_bounds_cannot_bypass_decode(tmp_path, change):
    source, destination = tmp_path / 'test.wav', tmp_path / 'out.wav'
    source.write_bytes(change(wav_chunk(b'\0\0' * 4000)))
    assert _copy_capture_pcm(source, destination) is None
    assert not destination.exists()


def test_aliases_cannot_overwrite_the_source(tmp_path):
    source = tmp_path / 'test.wav'
    data = wav_chunk(b'\0\0' * 4000)
    source.write_bytes(data)
    with pytest.raises(AudioError):
        decode_audio(source, source, 'wav')
    alias = tmp_path / 'alias.wav'
    alias.hardlink_to(source)
    with pytest.raises(AudioError):
        decode_audio(source, alias, 'wav')
    assert source.read_bytes() == data


def test_capture_pcm_matches_real_ffmpeg_samples(tmp_path):
    if not shutil.which('ffmpeg'):
        pytest.skip('Real FFmpeg comparison requires the local decoder')
    source, fast, baseline = [tmp_path / p for p in ('in.wav', 'fast.wav', 'baseline.wav')]
    samples = struct.pack('<hhhhhh', -32768, -1, 0, 1, 30000, 32767) * 40000
    source.write_bytes(wav_chunk(samples))
    assert decode_audio(source, fast, 'wav') == 15
    subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-i', str(source),
                    '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(baseline)], check=True, timeout=30)
    with wave.open(io.BytesIO(fast.read_bytes())) as a, wave.open(str(baseline)) as b:
        assert a.getnframes() == b.getnframes() == 240000
        assert a.readframes(240000) == b.readframes(240000) == samples

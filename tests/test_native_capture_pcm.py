"""Explicit local-only native ASR check; no model or media downloads in tests."""
import hashlib
import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(os.environ.get('RUN_NATIVE_ASR_TEST') != '1',
                    reason='Explicit licensed local audio and model required')
def test_capture_pcm_fast_path_reaches_real_model_with_bound_source(monkeypatch):
    from lecture_copilot.asr.warm_service import WarmTranscriptionService
    from lecture_copilot.classroom_benchmark import open_audio, wav_chunk

    model = os.environ.get('NATIVE_ASR_MODEL')
    audio_path = os.environ.get('NATIVE_ASR_AUDIO')
    assert model and audio_path
    assert Path(model).is_dir() and Path(audio_path).is_file()
    original = subprocess.run

    def no_decoder(command, *args, **kwargs):
        assert not str(command[0]).endswith('ffmpeg'), 'Canonical capture invoked FFmpeg'
        return original(command, *args, **kwargs)

    monkeypatch.setattr('lecture_copilot.asr.audio.subprocess.run', no_decoder)
    service = WarmTranscriptionService(Path(model), 90)
    try:
        with open_audio(audio_path) as stream:
            assert stream.getnframes() >= 104 * 15 * 16000
            for sequence in (0, 100, 103):
                stream.setpos(sequence * 15 * 16000)
                data = wav_chunk(stream.readframes(240000))
                result = service.transcribe('explicit-native.wav', data, 'en')
                assert result.source.sha256 == hashlib.sha256(data).hexdigest()
                assert result.engine == 'faster-whisper' and result.language == 'en'
                assert result.duration_seconds == 15 and result.corrected_text is None
                assert result.decode_timing and not result.decode_timing.first_pass_word_alignment
                assert result.raw_text.strip(), 'Selected local fixture returned empty speech'
    finally:
        service.close()
    assert service._process is None

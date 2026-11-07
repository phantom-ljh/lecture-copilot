import io
import json
import wave
from types import SimpleNamespace

import pytest

from lecture_copilot import classroom_benchmark as benchmark


class Clock:
    def __init__(self):
        self.now = 0
        self.waits = []

    def clock(self):
        return self.now

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


class ASR:
    def __init__(self, clock, text='PRIVATE classroom text', error=None):
        self.clock, self.text, self.error = clock, text, error
        self.frames = []
        self.closed = False

    def transcribe(self, filename, data, language):
        assert filename == 'benchmark.wav' and language == 'en'
        with wave.open(io.BytesIO(data)) as audio:
            self.frames.append(audio.getnframes())
        self.clock.now += 8
        if self.error:
            raise self.error
        return SimpleNamespace(raw_text=self.text, language='en')

    def close(self):
        self.closed = True


class Translator:
    def __init__(self, clock, mismatch=False):
        self.clock, self.mismatch = clock, mismatch
        self.calls = 0
        self.closed = False

    def translate(self, text):
        self.calls += 1
        self.clock.now += 2
        return SimpleNamespace(source_text='other' if self.mismatch else text,
                               translated_text='PRIVATE translation')

    def close(self):
        self.closed = True


def audio(seconds=31):
    return wave.open(io.BytesIO(benchmark.wav_chunk(b'\0\0' * (16000 * seconds))))


@pytest.mark.parametrize('paced', [False, True])
def test_replay_cadence_tail_and_simulated_vs_observed_lag(paced):
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    with audio() as source:
        report = benchmark.run(source, asr, translator, paced=paced, clock=clock.clock, wait=clock.wait)
    assert report['status'] == 'completed' and report['all_chunks_translated']
    assert report['completed_audio_seconds'] == 31
    assert asr.frames == [240000, 240000, 16000]
    assert [c['simulated_completion_delay_seconds'] for c in report['chunks']] == [10, 10, 19]
    assert [c['observed_completion_delay_seconds'] for c in report['chunks']] == ([10, 10, 19] if paced else [None]*3)
    assert clock.waits == ([15, 5] if paced else [])
    assert report['max_observed_asr_completion_delay_seconds'] == (17 if paced else None)
    assert report['scheduling_policy'] == 'serial'
    assert all(c['asr_completion_elapsed_seconds'] <= c['completion_elapsed_seconds'] for c in report['chunks'])
    assert report['elapsed_seconds'] == (50 if paced else 30)
    assert 'PRIVATE' not in json.dumps(report)
    assert not report['microphone_tested'] and not report['browser_pipeline_tested']


@pytest.mark.parametrize('error,status', [(RuntimeError('PRIVATE path'), 'failed'), (KeyboardInterrupt(), 'interrupted')])
def test_fail_fast_and_interrupt_preserve_partial_report(error, status):
    clock = Clock()
    asr, translator = ASR(clock, error=error), Translator(clock)
    with audio() as source:
        report = benchmark.run(source, asr, translator, clock=clock.clock)
    assert report['status'] == status and len(report['chunks']) == 1
    assert report['completed_audio_seconds'] == 0 and translator.calls == 0
    assert 'PRIVATE' not in json.dumps(report)


def test_empty_speech_does_not_masquerade_as_translation_success():
    clock = Clock()
    with audio(15) as source:
        report = benchmark.run(source, ASR(clock, text=''), Translator(clock), clock=clock.clock)
    assert report['status'] == 'completed' and not report['all_chunks_translated']
    assert report['translated_chunks'] == 0
    assert report['chunks'][0]['translation_status'] == 'empty'


def test_wrong_translation_source_stops_replay():
    clock = Clock()
    with audio() as source:
        report = benchmark.run(source, ASR(clock), Translator(clock, True), clock=clock.clock)
    assert report['status'] == 'failed'
    assert report['chunks'][0]['failed_stage'] == 'translation'
    assert report['chunks'][0]['translation_seconds'] == 2


def test_truncated_audio_is_reported_without_processing_missing_samples(tmp_path):
    path = tmp_path / 'private.wav'
    path.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000)[:-100])
    clock = Clock()
    with benchmark.open_audio(path) as source:
        report = benchmark.run(source, ASR(clock), Translator(clock), clock=clock.clock)
    assert report['status'] == 'failed' and report['chunks'] == []


@pytest.mark.parametrize('cleanup_failure', [False, True])
def test_cli_report_exclusive_output_and_both_services_closed(tmp_path, monkeypatch, capsys, cleanup_failure):
    from lecture_copilot import profile, setup_checks
    from lecture_copilot.config import Settings
    monkeypatch.setattr(profile, 'apply', lambda *args: (Settings(), None))
    monkeypatch.setattr(setup_checks, 'build_report', lambda config: SimpleNamespace(components=[
        SimpleNamespace(id=name, available=True, issues=[]) for name in ('asr', 'translation')]))
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    if cleanup_failure:
        def fail_close():
            translator.closed = True
            raise RuntimeError('private cleanup failure')
        translator.close = fail_close
    def factory(config, stack):
        stack.callback(asr.close)
        stack.callback(translator.close)
        return asr, translator
    monkeypatch.setattr(benchmark, 'services', factory)
    source, target = tmp_path / 'private.wav', tmp_path / 'report.json'
    source.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000))
    args = ['--profile', 'private-profile.json', '--audio', str(source), '--output', str(target)]
    assert benchmark.main(args) == (1 if cleanup_failure else 0)
    assert asr.closed and translator.closed
    report = json.loads(target.read_text())
    assert report['cleanup_completed'] == (not cleanup_failure)
    assert report['all_chunks_translated']
    before = target.read_bytes()
    assert benchmark.main(args) == 2
    assert target.read_bytes() == before
    assert 'private' not in capsys.readouterr().out


@pytest.mark.parametrize('cadence,count', [(10, 360), (15, 240), (30, 120)])
def test_hour_replay_is_bounded_and_paced_without_real_sleep(cadence, count):
    class HourAudio:
        def getnframes(self):
            return 16000 * 3600

        def readframes(self, frames):
            assert frames <= 480000
            return b'\0\0' * frames

    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    report = benchmark.run(HourAudio(), asr, translator, chunk_seconds=cadence,
                           paced=True, clock=clock.clock, wait=clock.wait)
    assert report['status'] == 'completed' and report['all_chunks_translated']
    assert len(report['chunks']) == translator.calls == count
    assert report['completed_audio_seconds'] == 3600
    assert report['elapsed_seconds'] == 3610
    assert report['max_observed_completion_delay_seconds'] == 10
    assert report['chunks_slower_than_audio'] == 0


def test_repeat_rewinds_source_without_losing_cross_boundary_samples():
    frames = 20 * 16000
    import array
    import sys

    values = array.array('h', (i % 30000 - 15000 for i in range(frames)))
    if sys.byteorder != 'little':
        values.byteswap()
    pcm = values.tobytes()
    captured = []
    clock = Clock()
    class CaptureASR(ASR):
        def transcribe(self, filename, data, language):
            with wave.open(io.BytesIO(data)) as part:
                captured.append(part.readframes(part.getnframes()))
            return super().transcribe(filename, data, language)
    with wave.open(io.BytesIO(benchmark.wav_chunk(pcm))) as stream:
        report = benchmark.run(stream, CaptureASR(clock), Translator(clock), repeat=3, clock=clock.clock)
    assert b''.join(captured) == pcm * 3
    assert report['input_audio_seconds'] == 60 and report['source_audio_seconds'] == 20
    assert report['repeated_input'] and report['repeat_count'] == 3
    assert not report['representative_classroom_verified']
    assert len(report['chunks']) == 4


@pytest.mark.parametrize('source_frames,repeat', [
    (16000, 0), (16000, 361), (16000, True), (16000, 1.5),
    (15999, 2), (16000*3600, 2), (0, 1),
])
def test_repeat_budget_rejects_invalid_or_excessive_work(source_frames, repeat):
    with pytest.raises(ValueError):
        benchmark.repeat_frames(source_frames, repeat)


def test_one_hour_repeat_is_explicit_and_paced():
    clock = Clock()
    with audio(15) as source:
        report = benchmark.run(source, ASR(clock), Translator(clock), repeat=240,
                               paced=True, clock=clock.clock, wait=clock.wait)
    assert report['input_audio_seconds'] == 3600 and report['source_audio_seconds'] == 15
    assert report['repeat_count'] == 240 and report['elapsed_seconds'] == 3610
    assert len(report['chunks']) == 240 and report['all_chunks_translated']
    assert not report['classroom_endurance_verified']


@pytest.mark.parametrize('overlap', [False, True])
def test_decode_stage_diagnostics_export_only_numeric_fields(overlap):
    from lecture_copilot.asr.models import ASRDecodeTiming
    clock = Clock()
    class TimedASR(ASR):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            result.decode_timing = ASRDecodeTiming(first_pass_seconds=3, alignment_retry_seconds=4)
            return result
    with audio(15) as source:
        report = benchmark.run(source, TimedASR(clock), Translator(clock),
                               overlap_translation=overlap, clock=clock.clock, wait=clock.wait)
    assert report['status'] == 'completed'
    assert report['chunks'][0]['native_decode_timing'] == {
        'first_pass_seconds': 3.0, 'alignment_retry_seconds': 4.0,
        'first_pass_word_alignment': False, 'text_token_decode': False,
        'vad_policy': 'native', 'vad_retained_seconds': None}
    assert 'PRIVATE' not in json.dumps(report)


@pytest.mark.parametrize('overlap', [False, True])
@pytest.mark.parametrize('recovered', [False, True])
def test_replay_reports_text_free_translation_recovery(overlap, recovered):
    clock = Clock()
    class RecoveryTranslator(Translator):
        def translate(self, text):
            result = super().translate(text)
            result.chunks = [SimpleNamespace(source_text='PRIVATE',
                decode_recovery='punctuation_split_after_decode_limit' if recovered else None),
                SimpleNamespace(source_text='PRIVATE', decode_recovery=None)]
            return result
    with audio(15) as source:
        report = benchmark.run(source, ASR(clock), RecoveryTranslator(clock),
            overlap_translation=overlap, clock=clock.clock)
    assert report['status'] == 'completed'
    assert report['chunks'][0]['translation_decode_recovery_chunks'] == int(recovered)
    assert 'PRIVATE' not in json.dumps(report)

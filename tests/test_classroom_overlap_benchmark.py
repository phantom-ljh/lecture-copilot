import io
import json
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from test_classroom_benchmark import ASR, Clock, Translator, audio

from lecture_copilot import classroom_benchmark as benchmark


@pytest.mark.parametrize('mismatch,error,state', [
    (False, None, 'completed'), (True, None, 'failed'),
    (False, RuntimeError('PRIVATE native error'), 'failed'),
    (False, KeyboardInterrupt(), 'interrupted'),
])
def test_next_asr_advances_while_translation_is_held_and_failure_stops(mismatch, error, state):
    started, next_asr, release = threading.Event(), threading.Event(), threading.Event()
    calls = []
    class Recognition:
        def transcribe(self, filename, data, language):
            calls.append('asr')
            if len(calls) == 2:
                assert started.wait(3)
                next_asr.set()
            return SimpleNamespace(raw_text='PRIVATE lecture', language='en')
    class Translation:
        def translate(self, text):
            started.set()
            assert release.wait(3)
            if error is not None:
                raise error
            return SimpleNamespace(source_text='wrong' if mismatch else text)
    with ThreadPoolExecutor(max_workers=1) as runner, audio(40) as source:
        future = runner.submit(benchmark.run, source, Recognition(), Translation(),
                               chunk_seconds=10, overlap_translation=True)
        try:
            assert next_asr.wait(3), 'second ASR was blocked by first translation'
            assert len(calls) == 2 and not future.done()
        finally:
            release.set()
        report = future.result(timeout=5)
    assert report['status'] == state
    assert len(calls) == (4 if state == 'completed' else 2)
    assert report['chunks'][0]['translation_status'] == state
    assert report['all_chunks_translated'] == (state == 'completed')
    if state != 'completed':
        assert report['chunks'][1]['status'] == 'cancelled'
        assert report['chunks'][1]['translation_status'] == 'not_attempted'
        assert report['asr_completed_audio_seconds'] == 20
    assert 'PRIVATE' not in json.dumps(report)
    assert report['scheduling_policy'] == 'bounded-two-stage-overlap'
    assert not report['quality_verified'] and not report['browser_pipeline_tested']


@pytest.mark.parametrize('paced', [False, True])
def test_repeat_preserves_pcm_and_short_tail_with_bounded_single_stage(paced):
    clock, captured = Clock(), []
    class Recognition(ASR):
        def transcribe(self, filename, data, language):
            with wave.open(io.BytesIO(data)) as part:
                captured.append(part.readframes(part.getnframes()))
            return super().transcribe(filename, data, language)
    pcm = b'\x01\x00' * (16_000 * 11)
    with wave.open(io.BytesIO(benchmark.wav_chunk(pcm))) as source:
        report = benchmark.run(source, Recognition(clock), Translator(clock), repeat=3,
            chunk_seconds=10, paced=paced, overlap_translation=True, clock=clock.clock, wait=clock.wait)
    assert b''.join(captured) == pcm * 3
    assert report['completed_audio_seconds'] == report['asr_completed_audio_seconds'] == 33
    assert len(report['chunks']) == report['translated_chunks'] == 4
    assert report['repeated_input'] and report['source_audio_seconds'] == 11
    assert all(c['asr_completion_elapsed_seconds'] <= c['completion_elapsed_seconds'] for c in report['chunks'])
    assert all(c['translation_queue_wait_seconds'] >= 0 for c in report['chunks'])
    assert report['max_observed_completion_delay_seconds'] is not None if paced else report['max_observed_completion_delay_seconds'] is None
    assert 'simulated_completion_delay_seconds' not in report['chunks'][0]
    assert not report['classroom_endurance_verified']


@pytest.mark.parametrize('text,expected', [('', 'empty'), ('PRIVATE', 'unsupported_language')])
def test_skipped_translation_is_not_success(text, expected):
    class Recognition:
        def transcribe(self, *args):
            return SimpleNamespace(raw_text=text, language='zh')
    clock, translator = Clock(), None
    with audio(1) as source:
        report = benchmark.run(source, Recognition(), translator, overlap_translation=True, clock=clock.clock)
    assert report['status'] == 'completed' and not report['all_chunks_translated']
    assert report['chunks'][0]['translation_status'] == expected
    assert report['completed_audio_seconds'] == 1


@pytest.mark.parametrize('error,state', [(RuntimeError('PRIVATE'), 'failed'), (KeyboardInterrupt(), 'interrupted')])
def test_asr_failure_drains_previous_translation_before_service_close(error, state):
    completed = threading.Event()
    class Recognition:
        calls = 0
        def transcribe(self, *args):
            self.calls += 1
            if self.calls == 2:
                raise error
            return SimpleNamespace(raw_text='PRIVATE', language='en')
    class Translation:
        def translate(self, text):
            completed.set()
            return SimpleNamespace(source_text=text)
    with audio(30) as source:
        report = benchmark.run(source, Recognition(), Translation(), overlap_translation=True)
    assert completed.is_set() and report['status'] == state
    assert report['chunks'][0]['status'] == 'completed'
    assert report['chunks'][1]['asr_status'] == state


def test_truncated_audio_and_invalid_repeat_are_bounded(tmp_path):
    path = tmp_path / 'input.wav'
    path.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000)[:-2])
    with benchmark.open_audio(path) as source:
        report = benchmark.run(source, None, None, overlap_translation=True)
    assert report['status'] == 'failed' and not report['chunks']
    assert report['service_work_over_audio_ratio'] is None
    with audio(10) as source, pytest.raises(ValueError):
        benchmark.run(source, None, None, overlap_translation=True, repeat=361)


def test_cli_overlap_writes_report_after_both_services_close(tmp_path, monkeypatch):
    from lecture_copilot import profile, setup_checks
    from lecture_copilot.config import Settings
    monkeypatch.setattr(profile, 'apply', lambda *args: (Settings(), None))
    monkeypatch.setattr(setup_checks, 'build_report', lambda config: SimpleNamespace(components=[
        SimpleNamespace(id=name, available=True, issues=[]) for name in ('asr', 'translation')]))
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    def factory(config, stack):
        stack.callback(asr.close)
        stack.callback(translator.close)
        return asr, translator
    monkeypatch.setattr(benchmark, 'services', factory)
    source, target = tmp_path / 'input.wav', tmp_path / 'report.json'
    source.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000))
    assert benchmark.main(['--profile', 'local.json', '--audio', str(source), '--output', str(target),
        '--overlap-translation', '--chunk-seconds', '10']) == 0
    report = json.loads(target.read_text())
    assert asr.closed and translator.closed and report['cleanup_completed']
    assert report['scheduling_policy'] == 'bounded-two-stage-overlap'
    before = target.read_bytes()
    assert benchmark.main(['--profile', 'local.json', '--audio', str(source), '--output', str(target),
        '--overlap-translation']) == 2
    assert target.read_bytes() == before


def test_one_hour_repeat_completes_360_chunks_without_queueing_all_text():
    class Recognition:
        count = 0
        def transcribe(self, *args):
            self.count += 1
            assert self.count - translator.count <= 2
            return SimpleNamespace(raw_text=f'PRIVATE {self.count}', language='en')
    class Translation:
        count = 0
        def translate(self, text):
            self.count += 1
            assert text == f'PRIVATE {self.count}'
            return SimpleNamespace(source_text=text)
    asr, translator = Recognition(), Translation()
    with audio(10) as source:
        report = benchmark.run(source, asr, translator, overlap_translation=True,
                               chunk_seconds=10, repeat=360)
    assert report['status'] == 'completed' and report['all_chunks_translated']
    assert report['completed_audio_seconds'] == 3600
    assert asr.count == translator.count == len(report['chunks']) == 360
    assert report['chunks'][-1]['sequence'] == 359
    assert not report['classroom_endurance_verified']
    assert 'PRIVATE' not in json.dumps(report)


def test_interrupt_during_paced_wait_drains_pending_translation():
    clock, release = Clock(), threading.Event()
    class HeldTranslation:
        def translate(self, text):
            assert release.wait(3)
            return SimpleNamespace(source_text=text)
    def wait(seconds):
        if clock.now >= 18:
            release.set()
            raise KeyboardInterrupt()
        clock.wait(seconds)
    asr = ASR(clock)
    with audio(60) as source:
        report = benchmark.run(source, asr, HeldTranslation(), overlap_translation=True,
            chunk_seconds=10, paced=True, clock=clock.clock, wait=wait)
    assert report['status'] == 'interrupted'
    assert len(report['chunks']) == 1 and len(asr.frames) == 1
    assert report['chunks'][0]['status'] == 'completed'
    assert report['translated_chunks'] == 1 and not report['all_chunks_translated']


def test_warm_translation_spawn_from_replay_thread_is_reused_and_closed(tmp_path, monkeypatch):
    from test_warm_translation import counting_worker

    from lecture_copilot.translation.warm_service import WarmTranslationService
    monkeypatch.setattr('lecture_copilot.translation.service.translation_available', lambda _: True)
    model = tmp_path / '模型 陆俊昊'
    model.mkdir()
    service = WarmTranslationService(model, 10, worker_target=counting_worker)
    class Recognition:
        def transcribe(self, *args):
            return SimpleNamespace(raw_text='PRIVATE lecture', language='en')
    try:
        with audio(31) as source:
            report = benchmark.run(source, Recognition(), service, overlap_translation=True,
                                   chunk_seconds=10)
        assert report['status'] == 'completed' and report['translated_chunks'] == 4
        assert (model / 'loads').read_text().splitlines() == ['loaded']
        assert service._process is not None and service._process.is_alive()
    finally:
        service.close()
    assert service._process is None and service._connection is None

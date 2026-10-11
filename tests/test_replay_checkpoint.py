import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from test_classroom_benchmark import ASR, Clock, Translator, audio

from lecture_copilot import classroom_benchmark as benchmark
from lecture_copilot.asr.caption_corpus import Cue
from lecture_copilot.classroom_caption_reference import CaptionReference, ScoringASR
from lecture_copilot.replay_checkpoint import ReplayCheckpoint


def writer(tmp_path, seconds=31, reference=None):
    path = tmp_path / 'PRIVATE.wav'
    path.write_bytes(benchmark.wav_chunk(b'\0\0' * (16000 * seconds)))
    return ReplayCheckpoint(tmp_path / 'checkpoints', path, reference=reference)


def read(checkpoint):
    return json.loads(checkpoint.path.read_text())


@pytest.mark.parametrize('overlap', [False, True])
def test_partial_then_final_is_hash_bound_text_free_and_not_fake_success(tmp_path, overlap):
    checkpoint = writer(tmp_path)
    clock = Clock()
    with audio() as source:
        report = benchmark.run(source, ASR(clock), Translator(clock), overlap_translation=overlap,
            clock=clock.clock, checkpoint=checkpoint)
    pending = read(checkpoint)
    assert pending['status'] == 'running' and not pending['all_chunks_translated']
    assert not pending['cleanup_completed'] and not pending['checkpoint']['run_finished']
    assert not pending['checkpoint']['measurement_complete']
    assert pending['completed_audio_seconds'] == 31
    assert pending['checkpoint']['audio_sha256'] == hashlib.sha256(checkpoint.audio_path.read_bytes()).hexdigest()
    assert 'PRIVATE' not in checkpoint.path.read_text()
    assert not pending['checkpoint']['resume_supported']
    assert report['status'] == 'completed'  # Saving never mutates the live report.
    report['cleanup_completed'] = True
    checkpoint.save(report, final=True)
    final = read(checkpoint)
    assert final['checkpoint']['measurement_complete'] and final['checkpoint']['run_finished']
    assert final['checkpoint']['audio_hash_verified_at_finish']
    assert final['status'] == 'completed' and final['all_chunks_translated']
    assert list(checkpoint.directory.iterdir()) == [checkpoint.path]


def test_caption_counts_survive_snapshot_without_transcript(tmp_path):
    reference = CaptionReference([Cue(0, 31, 'PRIVATE classroom text')], 31 * 16000, 15)
    checkpoint = writer(tmp_path, reference=reference)
    clock = Clock()
    with audio() as source:
        benchmark.run(source, ScoringASR(ASR(clock), reference), Translator(clock),
            clock=clock.clock, checkpoint=checkpoint)
    saved = read(checkpoint)['caption_comparison']
    assert saved['scored_chunks'] == 3
    assert saved['counts']['reference_units'] == 3
    assert not saved['personally_audio_reviewed'] and 'PRIVATE' not in checkpoint.path.read_text()


def test_overlap_saves_english_while_translation_is_still_running(tmp_path):
    started, release = threading.Event(), threading.Event()
    checkpoint = writer(tmp_path)
    observed = []
    def persist(report):
        checkpoint(report)
        snapshot = read(checkpoint)
        observed.append(snapshot)
        if not release.is_set() and len(snapshot['chunks']) == 2 and snapshot['chunks'][-1]['asr_status'] == 'completed':
            assert started.wait(3)
            assert snapshot['chunks'][-1]['status'] == 'pending'
            assert snapshot['translated_chunks'] == 0
            release.set()
    class HeldTranslation:
        def translate(self, text):
            started.set()
            assert release.wait(3)
            return SimpleNamespace(source_text=text)
    clock = Clock()
    with ThreadPoolExecutor(max_workers=1) as executor, audio() as source:
        future = executor.submit(benchmark.run, source, ASR(clock), HeldTranslation(),
                                 overlap_translation=True, checkpoint=persist)
        try:
            report = future.result(timeout=5)
        finally:
            release.set()
    assert report['status'] == 'completed' and any(s['translated_chunks'] == 0 for s in observed)


@pytest.mark.parametrize('operation', ['replace', 'fsync', 'budget'])
def test_write_failure_preserves_previous_complete_json(tmp_path, monkeypatch, operation):
    checkpoint = writer(tmp_path)
    report = {'status': 'completed', 'chunks': []}
    checkpoint(report)
    old = checkpoint.path.read_bytes()
    if operation == 'budget':
        monkeypatch.setattr('lecture_copilot.replay_checkpoint.MAX_CHECKPOINT_BYTES', 1)
    else:
        def fail(*args):
            raise OSError('PRIVATE disk failure')
        monkeypatch.setattr('lecture_copilot.replay_checkpoint.os.' + operation, fail)
    with pytest.raises((OSError, ValueError)):
        checkpoint(report)
    assert checkpoint.failed and checkpoint.path.read_bytes() == old
    assert list(checkpoint.directory.iterdir()) == [checkpoint.path]
    assert read(checkpoint)['checkpoint']['revision'] == 1


def test_existing_directory_and_changed_source_are_rejected(tmp_path):
    checkpoint = writer(tmp_path)
    checkpoint({'status': 'completed', 'chunks': []})
    before = checkpoint.path.read_bytes()
    with pytest.raises(FileExistsError):
        ReplayCheckpoint(checkpoint.directory, checkpoint.audio_path)
    checkpoint.audio_path.write_bytes(b'changed')
    with pytest.raises(ValueError):
        checkpoint.save({'status': 'completed', 'chunks': []}, final=True)
    assert checkpoint.path.read_bytes() == before and checkpoint.failed
    assert not checkpoint.audio_verified


@pytest.mark.parametrize('overlap', [False, True])
def test_checkpoint_failure_stops_new_calls_without_mislabelling_asr(tmp_path, overlap):
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    def fail(report):
        if report['chunks']:
            raise OSError('PRIVATE disk path')
    with audio() as source:
        report = benchmark.run(source, asr, translator, overlap_translation=overlap,
                               clock=clock.clock, checkpoint=fail)
    assert report['status'] == 'failed' and len(asr.frames) == 1
    if overlap:
        assert report['chunks'][0]['asr_status'] == 'completed' and translator.calls == 0


@pytest.mark.skipif(os.name != 'posix', reason='SIGKILL process termination check')
def test_process_kill_keeps_last_settled_progress(tmp_path):
    source = tmp_path / 'source.wav'
    source.write_bytes(benchmark.wav_chunk(b'\0\0' * (16000 * 45)))
    directory = tmp_path / 'killed'
    script = '''
import os,signal,sys
from types import SimpleNamespace
from lecture_copilot.classroom_benchmark import open_audio,run
from lecture_copilot.replay_checkpoint import ReplayCheckpoint
class ASR:
 def transcribe(self,*args): return SimpleNamespace(raw_text='PRIVATE',language='en')
class Translation:
 def translate(self,text): return SimpleNamespace(source_text=text)
def progress(n):
 if n==2: os.kill(os.getpid(),signal.SIGKILL)
checkpoint=ReplayCheckpoint(sys.argv[2],sys.argv[1])
with open_audio(sys.argv[1]) as audio:
 run(audio,ASR(),Translation(),checkpoint=checkpoint,progress=progress)
'''
    result = subprocess.run([sys.executable, '-c', script, str(source), str(directory)],
                            capture_output=True, timeout=10, check=False)
    assert result.returncode == -signal.SIGKILL
    saved = json.loads((directory / 'latest.json').read_text())
    assert len(saved['chunks']) == 2 and saved['completed_audio_seconds'] == 30
    assert saved['status'] == 'running' and not saved['checkpoint']['run_finished']
    assert not saved['checkpoint']['measurement_complete']
    assert 'PRIVATE' not in (directory / 'latest.json').read_text()


@pytest.mark.parametrize('overlap', [False, True])
def test_cli_final_checkpoint_after_cleanup_and_exclusive_directory(tmp_path, monkeypatch, overlap):
    from lecture_copilot import profile, setup_checks
    from lecture_copilot.config import Settings
    monkeypatch.setattr(profile, 'apply', lambda *args: (Settings(), None))
    monkeypatch.setattr(setup_checks, 'build_report', lambda config: SimpleNamespace(components=[
        SimpleNamespace(id=name, available=True, issues=[]) for name in ('asr', 'translation')]))
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    def services(config, stack):
        stack.callback(asr.close)
        stack.callback(translator.close)
        return asr, translator
    monkeypatch.setattr(benchmark, 'services', services)
    source = tmp_path / 'input.wav'
    source.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000))
    target, directory = tmp_path / 'report.json', tmp_path / 'progress'
    args = ['--profile', 'local.json', '--audio', str(source), '--output', str(target),
            '--checkpoint-dir', str(directory)] + (['--overlap-translation'] if overlap else [])
    assert benchmark.main(args) == 0
    saved = json.loads((directory / 'latest.json').read_text())
    assert asr.closed and translator.closed and saved['checkpoint']['measurement_complete']
    assert json.loads(target.read_text())['checkpoint_audio_verified']
    original = (directory / 'latest.json').read_bytes()
    args[args.index(str(target))] = str(tmp_path / 'second.json')
    assert benchmark.main(args) == 2
    assert (directory / 'latest.json').read_bytes() == original
    assert not (tmp_path / 'second.json').exists()


@pytest.mark.parametrize('overlap', [False, True])
def test_one_hour_equivalent_checkpoints_are_bounded_and_continuous(tmp_path, overlap):
    checkpoint = writer(tmp_path, seconds=10)
    clock = Clock()
    with audio(10) as source:
        report = benchmark.run(source, ASR(clock), Translator(clock), overlap_translation=overlap,
            repeat=360, chunk_seconds=10, clock=clock.clock, checkpoint=checkpoint)
    saved = read(checkpoint)
    assert report['status'] == 'completed' and saved['completed_audio_seconds'] == 3600
    assert saved['translated_chunks'] == len(saved['chunks']) == 360
    assert saved['chunks'][-1]['sequence'] == 359
    assert list(checkpoint.directory.iterdir()) == [checkpoint.path]
    assert checkpoint.path.stat().st_size < 4 * 1024 * 1024
    assert not saved['checkpoint']['measurement_complete']
    assert not saved['classroom_endurance_verified']


def test_failed_cleanup_cannot_finalize_successful_measurement(tmp_path, monkeypatch):
    from lecture_copilot.config import Settings
    clock = Clock()
    asr, translator = ASR(clock), Translator(clock)
    def services(config, stack):
        stack.callback(asr.close)
        def fail_close():
            translator.close()
            raise RuntimeError('PRIVATE cleanup')
        stack.callback(fail_close)
        return asr, translator
    monkeypatch.setattr(benchmark, 'services', services)
    source = tmp_path / 'source.wav'
    source.write_bytes(benchmark.wav_chunk(b'\0\0' * 16000))
    args = SimpleNamespace(output=tmp_path / 'report.json', audio=source,
        checkpoint_dir=tmp_path / 'progress', chunk_seconds=15, paced=False,
        repeat=1, overlap_translation=False, caption_reference=None)
    with benchmark.open_audio(source) as stream:
        assert benchmark.execute(Settings(), stream, args) == 1
    saved = json.loads((args.checkpoint_dir / 'latest.json').read_text())
    assert saved['status'] == 'failed' and not saved['cleanup_completed']
    assert saved['checkpoint']['run_finished'] and not saved['checkpoint']['measurement_complete']
    assert asr.closed and translator.closed

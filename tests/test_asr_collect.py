import hashlib
import json
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from test_capture import wav
from test_capture_transcripts import FakeASR

from lecture_copilot.asr import collect as module
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable
from lecture_copilot.asr.collect import AudioFiles, CollectionPlan, collect, local_plan
from lecture_copilot.asr.evaluation import EvaluationCorpus, EvaluationSample, evaluate


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / 'audio'; root.mkdir()
    samples, files = [], []
    for i in range(3):
        data = wav(1600 + i, value=123 + i); name = f'{i}.wav'
        (root / name).write_bytes(data)
        samples.append(EvaluationSample(sample_id=f'sample-{i}', audio_sha256=hashlib.sha256(data).hexdigest(),
            duration_seconds=(1600 + i) / 16000, reference=' original text ', accent='synthetic',
            subject='fixture', speaker_id=f'fake-{i}', terms=['original text'], provenance={
                'dataset':'test', 'item':name, 'permission_note':'generated PCM, invented text'}))
        files.append({'sample_id':f'sample-{i}', 'path':name})
    corpus = EvaluationCorpus(corpus_id='test', evidence_kind='synthetic', samples=samples)
    mapping = AudioFiles(files=files)
    plan = CollectionPlan(run_id='one', engine='synthetic', engine_version='1', model_name='fixture',
        model_sha256='a' * 64, assets_sha256='b' * 64, configuration_note='fake provider',
        timeout_seconds=10, python_version='test', platform_system='test', platform_machine='test')
    return corpus, mapping, root, tmp_path / 'output', plan


class Provider(FakeASR):
    def __init__(self, outcomes=None):
        super().__init__(); self.outcomes = outcomes or {}; self.closed = False

    def transcribe(self, filename, data, language):
        if filename in self.outcomes:
            self.calls.append(filename)
            raise self.outcomes[filename]
        result = super().transcribe(filename, data, language)
        result.engine_version = '1'; result.model_sha256 = 'a' * 64
        return result

    def close(self):
        self.closed = True


def execute(inputs, provider, **kwargs):
    return collect(*inputs, lambda: provider, **kwargs)


def test_collection_full_original_evidence_exports_report_and_no_redecode(inputs):
    provider = Provider(); ticks = iter([0., .5, 1., 1.5, 2., 2.5])
    runs = execute(inputs, provider, clock=lambda: next(ticks))
    corpus, _, _, output, _ = inputs
    assert len(provider.calls) == 3 and provider.closed
    assert json.loads((output / 'runs.json').read_text()) == runs.model_dump(mode='json')
    assert json.loads((output / 'report.json').read_text()) == evaluate(corpus, runs)
    evidence = [json.loads(line) for line in (output / 'evidence.jsonl').read_text().splitlines()]
    assert evidence[0]['corpus_sha256'] and evidence[0]['plan']['assets_sha256'] == 'b' * 64
    assert all(r['service_call_seconds'] == .5 for r in evidence[1:])
    assert evidence[1]['result']['raw_text'] == ' original text '
    assert all(p.status == 'completed' for p in runs.runs[0].predictions)
    resumed = Provider()
    assert execute(inputs, resumed) == runs
    assert resumed.calls == [] and resumed.closed is False


def test_interruption_commits_prefix_and_resumes_pending(inputs):
    provider = Provider({'1.wav':KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        execute(inputs, provider)
    output = inputs[3]
    assert provider.closed and not (output / 'runs.json').exists()
    with sqlite3.connect(output / 'receipts.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM receipts').fetchone()[0] == 1
    leftover = output / 'collection-export-interrupted.tmp'; leftover.write_text('unfinished')
    resumed = Provider(); runs = execute(inputs, resumed)
    assert len(resumed.calls) == 2 and runs.runs[0].predictions[0].status == 'completed'
    assert not leftover.exists()


def test_failure_timeout_and_unavailable_are_explicit_and_not_retried(inputs):
    provider = Provider({'0.wav':ASRFailed('private error'), '1.wav':ASRTimeout('secret timeout')})
    runs = execute(inputs, provider)
    assert [p.status for p in runs.runs[0].predictions] == ['failed', 'timeout', 'completed']
    assert 'private error' not in (inputs[3] / 'evidence.jsonl').read_text()
    assert 'secret timeout' not in (inputs[3] / 'evidence.jsonl').read_text()
    resumed = Provider(); assert execute(inputs, resumed) == runs and not resumed.calls


def test_unavailable_stops_later_calls_but_keeps_committed_failure(inputs):
    provider = Provider({'0.wav':ASRUnavailable('missing package')})
    with pytest.raises(ASRUnavailable):
        execute(inputs, provider)
    assert len(provider.calls) == 1 and provider.closed
    resumed = Provider(); runs = execute(inputs, resumed)
    assert len(resumed.calls) == 2 and runs.runs[0].predictions[0].status == 'failed'


@pytest.mark.parametrize('case', ['hash', 'duration', 'truncated', 'missing', 'reference_budget'])
def test_preflight_checks_whole_corpus_before_model_calls(inputs, case):
    corpus, _, root, _, _ = inputs
    if case == 'hash':
        (root / '2.wav').write_bytes(wav(1602, value=999))
    elif case == 'duration':
        corpus.samples[2].duration_seconds = .3
    elif case == 'truncated':
        bad = (root / '2.wav').read_bytes()[:-2]; (root / '2.wav').write_bytes(bad)
        corpus.samples[2].audio_sha256 = hashlib.sha256(bad).hexdigest()
    elif case == 'missing':
        (root / '2.wav').unlink()
    else:
        corpus.samples[2].reference = 'x' * 2001; corpus.samples[2].terms = []
    provider = Provider()
    with pytest.raises(ValueError):
        execute(inputs, provider)
    assert provider.calls == [] and not inputs[3].exists()


@pytest.mark.parametrize('path', ['../outside.wav', '/tmp/outside.wav', 'C:/outside.wav',
    'sub/../file.wav', 'a\\file.wav', './file.wav'])
def test_path_traversal_rejected(path):
    with pytest.raises(ValueError):
        AudioFiles(files=[{'sample_id':'one', 'path':path}])


def test_symlink_escape_and_foreign_output_rejected_before_provider(inputs, tmp_path):
    outside = tmp_path / 'outside.wav'; outside.write_bytes((inputs[2] / '0.wav').read_bytes())
    (inputs[2] / '0.wav').unlink(); (inputs[2] / '0.wav').symlink_to(outside)
    with pytest.raises(ValueError):
        execute(inputs, Provider())
    (inputs[2] / '0.wav').unlink(); (inputs[2] / '0.wav').write_bytes(outside.read_bytes())
    inputs[3].mkdir(); foreign = inputs[3] / 'important.txt'; foreign.write_text('preserve')
    with pytest.raises(ValueError):
        execute(inputs, Provider())
    assert foreign.read_text() == 'preserve'


@pytest.mark.parametrize('field,value', [('model_name','other'), ('engine_version','2'),
    ('model_sha256','f' * 64), ('source_size',123), ('raw_text','x' * 2001)])
def test_faulty_provider_cannot_publish_completed_predictions(inputs, field, value):
    class Faulty(Provider):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            if field == 'source_size':
                result.source.size_bytes = value
            elif field == 'raw_text':
                result.segments[0].text = value; result.raw_text = value
            else:
                setattr(result, field, value)
            return result
    runs = execute(inputs, Faulty())
    assert all(p.status == 'failed' and p.raw_text is None for p in runs.runs[0].predictions)
    assert 'invalid_result' in (inputs[3] / 'evidence.jsonl').read_text()


def test_provider_mutation_cannot_change_prior_receipts(inputs):
    class Mutating(Provider):
        previous = None

        def transcribe(self, *args):
            if self.previous is not None:
                self.previous.raw_text = 'invented'; self.previous.segments[0].text = 'invented'
            self.previous = super().transcribe(*args)
            return self.previous
    runs = execute(inputs, Mutating())
    assert all(p.raw_text == ' original text ' for p in runs.runs[0].predictions)
    assert 'invented' not in (inputs[3] / 'evidence.jsonl').read_text()


@pytest.mark.parametrize('case', ['checksum', 'semantic', 'header', 'gap'])
def test_corruption_and_changed_settings_fail_closed(inputs, case):
    execute(inputs, Provider())
    with sqlite3.connect(inputs[3] / 'receipts.sqlite3') as db:
        if case == 'checksum':
            db.execute('UPDATE receipts SET sha256=? WHERE sequence=2', ('f' * 64,))
        elif case == 'gap':
            db.execute('DELETE FROM receipts WHERE sequence=1')
        else:
            table = 'header' if case == 'header' else 'receipts'
            data = json.loads(db.execute(f'SELECT data FROM {table} LIMIT 1').fetchone()[0])
            if case == 'header':
                data['plan']['model_name'] = 'other'
            else:
                data['result']['source']['size_bytes'] = 123
            blob = json.dumps(data).encode()
            db.execute(f'UPDATE {table} SET data=?,sha256=?' + (' WHERE sequence=0' if table == 'receipts' else ''),
                       (blob, hashlib.sha256(blob).hexdigest()))
    provider = Provider()
    with pytest.raises(ValueError):
        execute(inputs, provider)
    assert provider.calls == []


def test_changed_plan_duplicate_map_budget_and_concurrent_calls(inputs, monkeypatch):
    execute(inputs, Provider())
    inputs[4].configuration_note = 'different settings'
    with pytest.raises(ValueError):
        execute(inputs, Provider())
    inputs[4].configuration_note = 'fake provider'
    monkeypatch.setattr(module, 'MAX_STORE_BYTES', 1)
    with pytest.raises(ValueError):
        execute(inputs, Provider())
    monkeypatch.undo()
    with module.collection_lock(inputs[3]), pytest.raises(sqlite3.OperationalError):
        execute(inputs, Provider())
    inputs[1].files[1] = inputs[1].files[0]
    with pytest.raises(ValueError):
        execute(inputs, Provider())


def test_model_plan_hashes_required_and_optional_assets_without_paths(tmp_path, monkeypatch):
    model = tmp_path / 'tiny'; model.mkdir()
    for name in ['model.bin', 'config.json', 'tokenizer.json', 'preprocessor_config.json']:
        (model / name).write_bytes(name.encode())
    monkeypatch.setattr(module, 'version', lambda _: 'test-version')
    first = local_plan(model, 'local', 'test hardware', 180, True)
    assert first.model_sha256 == hashlib.sha256(b'model.bin').hexdigest()
    assert str(tmp_path) not in first.model_dump_json()
    (model / 'tokenizer.json').write_text('changed')
    second = local_plan(model, 'local', 'test hardware', 180, True)
    assert first.assets_sha256 != second.assets_sha256 and first.model_sha256 == second.model_sha256
    (model / 'model.bin').unlink()
    with pytest.raises(ValueError):
        local_plan(model, 'local', 'test hardware', 180, True)


def test_cli_private_errors_and_input_protection(inputs, tmp_path):
    corpus, mapping, root, _, _ = inputs
    source, manifest = tmp_path / 'corpus.json', tmp_path / 'audio.json'
    source.write_text(corpus.model_dump_json()); manifest.write_text(mapping.model_dump_json())
    args = [sys.executable, '-m', 'lecture_copilot.asr.collect', str(source), str(manifest),
        '--audio-root', str(root), '--model', str(tmp_path / 'SECRET_PATH'), '--output-dir', str(tmp_path / 'new'),
        '--run-id', 'test', '--hardware-note', 'test']
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and 'SECRET_PATH' not in result.stderr and result.stdout == ''
    guarded = tmp_path / 'guard'; guarded.mkdir()
    source = guarded / 'runs.json'; source.write_text(corpus.model_dump_json()); before = source.read_bytes()
    args[3] = str(source); args[args.index('--output-dir') + 1] = str(guarded)
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and source.read_bytes() == before


def test_synthetic_fixture_can_feed_collection_with_independent_provider(tmp_path):
    fixture = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'tools' / 'benchmark_asr_fixture.py'))
    corpus, _, clips = fixture['build_fixture']()
    for name, data in clips.items():
        (tmp_path / name).write_bytes(data)
    mapping = AudioFiles(files=[{'sample_id':s.sample_id, 'path':s.provenance.item} for s in corpus.samples])
    plan = CollectionPlan(run_id='fixture', engine='synthetic', engine_version='1', model_name='fixture',
        model_sha256='a' * 64, assets_sha256='b' * 64, configuration_note='fake', timeout_seconds=10,
        python_version='test', platform_system='test', platform_machine='test')
    runs = collect(corpus, mapping, tmp_path, tmp_path / 'collected', plan, Provider)
    assert len(runs.runs[0].predictions) == 3


class CollectionWorkerProvider:
    def __init__(self, model_path):
        from test_warm_transcription import CountingProvider
        self.inner = CountingProvider(model_path)

    def transcribe(self, audio, source, duration, language):
        result = self.inner.transcribe(audio, source, duration, language)
        result.engine_version = '1'; result.model_sha256 = 'a' * 64
        return result


class FailingCollectionWorkerProvider(CollectionWorkerProvider):
    def transcribe(self, audio, source, duration, language):
        if source.filename == '1.wav':
            return self.inner.transcribe(audio, source, duration, 'failed')
        return super().transcribe(audio, source, duration, language)


def collection_worker(connection, model_path):
    from lecture_copilot.asr.warm_worker import serve_worker
    serve_worker(connection, model_path, CollectionWorkerProvider)


def failing_collection_worker(connection, model_path):
    from lecture_copilot.asr.warm_worker import serve_worker
    serve_worker(connection, model_path, FailingCollectionWorkerProvider)


@pytest.mark.parametrize('fail', [False, True])
def test_real_ffmpeg_and_spawned_worker_collect_resume_and_release(inputs, tmp_path, fail):
    from test_warm_transcription import assert_temporary_audio_removed

    from lecture_copilot.asr.warm_service import WarmTranscriptionService

    model = tmp_path / 'worker-model'; model.mkdir()
    inputs[4].engine = 'test'; inputs[4].model_name = 'counting'
    worker = failing_collection_worker if fail else collection_worker
    service = WarmTranscriptionService(model, 10, worker_target=worker)
    runs = execute(inputs, service)
    assert [p.status for p in runs.runs[0].predictions] == ['completed', 'failed' if fail else 'completed', 'completed']
    assert len((model / 'loads').read_text().splitlines()) == (2 if fail else 1)
    assert service._process is None and service._connection is None
    assert_temporary_audio_removed(model)
    assert execute(inputs, Provider()) == runs


def test_abrupt_process_exit_releases_collection_lock(tmp_path):
    directory = tmp_path / 'locked'; directory.mkdir()
    script = ('import sys; from pathlib import Path; '
              'from lecture_copilot.asr.collect import collection_lock; '
              'lock=collection_lock(Path(sys.argv[1])); lock.__enter__(); '
              'print("ready",flush=True); sys.stdin.read()')
    child = subprocess.Popen([sys.executable, '-c', script, str(directory)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        assert child.stdout.readline().strip() == b'ready'
        with pytest.raises(sqlite3.OperationalError), module.collection_lock(directory):
            pass
        child.kill(); child.wait(timeout=5)
        with module.collection_lock(directory):
            pass
    finally:
        if child.poll() is None:
            child.kill(); child.wait(timeout=5)
        child.stdin.close(); child.stdout.close()

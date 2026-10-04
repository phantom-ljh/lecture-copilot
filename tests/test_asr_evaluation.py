import hashlib
import json
import os
import runpy
import subprocess
import sys

import pytest
from pydantic import ValidationError
from test_capture import wav
from test_capture_transcripts import FakeASR

from lecture_copilot.asr import evaluation
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRun,
    EvaluationRuns,
    EvaluationSample,
    Prediction,
    evaluate,
    prediction_from_result,
)


def sample(identifier, reference, *, terms=(), accent='indian-english', subject='accounting', duration=1):
    return EvaluationSample(sample_id=identifier, audio_sha256=hashlib.sha256(identifier.encode()).hexdigest(),
        duration_seconds=duration, reference=reference, terms=list(terms), accent=accent,
        subject=subject, speaker_id='speaker-' + identifier,
        provenance={'dataset':'synthetic-contract-fixture', 'item':identifier,
                    'permission_note':'synthetic text; no real speaker or model evidence'})


def corpus():
    return EvaluationCorpus(corpus_id='contract-test', evidence_kind='synthetic', samples=[
        sample('a', 'Cost of capital', terms=['cost of capital'], duration=2),
        sample('b', 'reciprocal lattice vector', terms=['reciprocal lattice'], subject='physics'),
        sample('c', '', accent='other', subject='silence')])


def run(c, identifier, texts, times=None):
    return EvaluationRun(run_id=identifier, engine='synthetic', model_name='fixture',
        engine_version='1', configuration_note='no model inference', predictions=[
            Prediction(sample_id=s.sample_id, audio_sha256=s.audio_sha256,
                       status='completed', raw_text=text, inference_seconds=(times or [.5] * len(texts))[i])
            for i, (s, text) in enumerate(zip(c.samples, texts))])


def test_fair_counts_terms_groups_weighted_speed_and_immutable_input():
    c = corpus(); r1 = run(c, 'one', ['COST of capital!', 'reciprocal vector', 'extra'])
    r2 = run(c, 'two', ['capital cost', 'reciprocal lattice vector', ''])
    before = c.model_dump_json(), r1.model_dump_json()
    report = evaluate(c, EvaluationRuns(runs=[r1, r2]))
    assert report['complete_comparison'] and report['common_sample_ids'] == ['a', 'b', 'c']
    first = report['runs'][0]['common_totals']
    assert first['wer']['reference_units'] == 6
    assert first['wer']['deletions'] == 1 and first['wer']['insertions'] == 1
    assert first['wer']['error_rate'] == pytest.approx(2 / 6)
    assert first['terms'] == {'expected':2, 'retained':1, 'recall':.5}
    assert first['real_time_factor'] == pytest.approx(1.5 / 4)
    assert report['runs'][0]['groups']['subject']['physics']['wer']['error_rate'] == pytest.approx(1 / 3)
    assert report['runs'][0]['groups']['accent']['other']['wer']['error_rate'] is None
    assert report['evidence_kind'] == 'synthetic' and report['unicode_version']
    assert (c.model_dump_json(), r1.model_dump_json()) == before
    serialized = json.dumps(report)
    assert 'COST of capital' not in serialized and 'reference' not in report['source_manifest'][0]


def test_failed_timeout_silence_are_explicit_and_use_common_subset():
    c = corpus(); r1 = run(c, 'one', ['wrong', 'reciprocal lattice vector', ''])
    r2 = run(c, 'two', ['Cost of capital', 'wrong', ''])
    r1.predictions[0] = Prediction(sample_id='a', audio_sha256=c.samples[0].audio_sha256, status='timeout')
    r2.predictions[1] = Prediction(sample_id='b', audio_sha256=c.samples[1].audio_sha256, status='failed')
    report = evaluate(c, EvaluationRuns(runs=[r1, r2]))
    assert report['common_sample_ids'] == ['c'] and report['excluded_sample_ids'] == ['a', 'b']
    assert report['complete_comparison'] is False
    assert report['runs'][0]['coverage'] == {'completed':2, 'failed':0, 'timeout':1, 'total':3, 'completion_rate':2/3}
    assert report['runs'][0]['common_totals']['wer']['error_rate'] is None
    assert report['runs'][0]['common_totals']['sample_count'] == 1
    r1.predictions[2] = Prediction(sample_id='c', audio_sha256=c.samples[2].audio_sha256, status='failed')
    report = evaluate(c, EvaluationRuns(runs=[r1, r2]))
    assert report['common_sample_ids'] == []
    assert report['runs'][0]['common_totals']['real_time_factor'] is None
    assert report['runs'][0]['common_totals']['terms']['recall'] is None


@pytest.mark.parametrize('mutation', ['missing', 'extra', 'duplicate', 'wrong_hash', 'duplicate_run'])
def test_incomparable_runs_are_rejected(mutation):
    c = corpus(); r = run(c, 'one', ['a', 'b', ''])
    if mutation == 'missing':
        r.predictions.pop()
    elif mutation == 'extra':
        r.predictions.append(r.predictions[0].model_copy(update={'sample_id':'not-in-corpus'}))
    elif mutation == 'duplicate':
        r.predictions[1] = r.predictions[0]
    elif mutation == 'wrong_hash':
        r.predictions[0].audio_sha256 = 'f' * 64
    with pytest.raises(ValueError):
        evaluate(c, EvaluationRuns(runs=[r, r] if mutation == 'duplicate_run' else [r]))


@pytest.mark.parametrize('field,value', [('terms',['invented']), ('terms',['cost', 'ＣＯＳＴ']),
    ('terms',['capital cost']), ('terms',['']), ('terms',['x' * 101]),
    ('duration_seconds',float('inf')), ('duration_seconds',True),
    ('duration_seconds',1e-300), ('reference','x' * 20001)])
def test_reference_terms_and_bounds(field, value):
    payload = corpus().samples[0].model_dump(); payload[field] = value
    with pytest.raises(ValidationError):
        EvaluationSample.model_validate(payload)
    assert sample('chinese', '累计折旧', terms=['累计折旧']).terms == ['累计折旧']
    assert sample('phrase', 'Cost of capital', terms=['COST OF capital!']).terms


@pytest.mark.parametrize('payload', [
    {'status':'completed'}, {'status':'completed', 'raw_text':'private', 'inference_seconds':float('nan')},
    {'status':'failed', 'raw_text':''}, {'status':'timeout', 'inference_seconds':1},
    {'status':'completed', 'raw_text':'private', 'inference_seconds':-1},
    {'status':'completed', 'raw_text':'private', 'inference_seconds':True},
    {'status':'completed', 'raw_text':'private', 'inference_seconds':1e300}])
def test_outcomes_cannot_hide_failures(payload):
    with pytest.raises(ValidationError):
        Prediction(sample_id='one', audio_sha256='a' * 64, **payload)


def test_duplicate_sources_budgets_and_revalidate_mutations(monkeypatch):
    c = corpus(); r = run(c, 'one', ['a', 'b', ''])
    bad = c.model_copy(deep=True); bad.samples[1].audio_sha256 = bad.samples[0].audio_sha256
    with pytest.raises(ValueError):
        evaluate(bad, EvaluationRuns(runs=[r]))
    monkeypatch.setattr(evaluation, 'MAX_COMPARISON_WORK', 1)
    with pytest.raises(ValueError, match='budget'):
        evaluate(c, EvaluationRuns(runs=[r]))
    monkeypatch.undo()
    r.predictions[0].raw_text = 'x' * 2001
    with pytest.raises(ValueError, match='2000'):
        evaluate(c, EvaluationRuns(runs=[r]))


def test_raw_result_adapter_checks_audio_duration_language_and_no_correction():
    audio = wav(1600)
    result = FakeASR().transcribe('fixture.wav', audio, 'en')
    s = sample('one', 'original text', duration=.1)
    s.audio_sha256 = result.source.sha256
    prediction = prediction_from_result(s, result)
    assert prediction.raw_text == result.raw_text
    for field, value in [('language','zh'), ('duration_seconds',.2), ('corrected_text','invented')]:
        with pytest.raises(ValueError):
            prediction_from_result(s, result.model_copy(update={field:value}))
    s.audio_sha256 = 'f' * 64
    with pytest.raises(ValueError):
        prediction_from_result(s, result)


def test_fingerprints_order_and_restarts_are_deterministic():
    c = corpus(); r = run(c, 'one', ['a', 'b', ''])
    collection = EvaluationRuns(runs=[r])
    first = evaluate(c, collection)
    assert first == evaluate(EvaluationCorpus.model_validate_json(c.model_dump_json()),
                             EvaluationRuns.model_validate_json(collection.model_dump_json()))
    r.predictions[0].raw_text = 'changed'
    second = evaluate(c, collection)
    assert first['corpus_sha256'] == second['corpus_sha256']
    assert first['runs'][0]['run_sha256'] != second['runs'][0]['run_sha256']


def test_cli_preserves_inputs_bounds_and_never_echoes_private_failures(tmp_path):
    c = corpus(); collection = EvaluationRuns(runs=[run(c, 'one', ['a', 'b', ''])])
    source, runs, target = [tmp_path / name for name in ['corpus.json', 'runs.json', 'report.json']]
    source.write_text(c.model_dump_json()); runs.write_text(collection.model_dump_json())
    arguments = [sys.executable, '-m', 'lecture_copilot.asr.evaluation', str(source), str(runs)]
    result = subprocess.run([*arguments, '--output', str(target)], capture_output=True, text=True, check=False)
    assert result.returncode == 0 and json.loads(target.read_text()) == evaluate(c, collection)
    original = source.read_bytes()
    result = subprocess.run([*arguments, '--output', str(source)], capture_output=True, text=True, check=False)
    assert result.returncode == 2 and source.read_bytes() == original
    source.write_text('{"private lecture": "SECRET PERSONAL CONTENT"}')
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and 'SECRET' not in result.stderr and result.stdout == ''
    source.write_bytes(b'x' * (evaluation.MAX_INPUT_BYTES + 1))
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 2


def test_cli_cannot_overwrite_hard_linked_input(tmp_path):
    c = corpus(); collection = EvaluationRuns(runs=[run(c, 'one', ['a', 'b', ''])])
    source, runs, target = [tmp_path / name for name in ['corpus.json', 'runs.json', 'linked.json']]
    source.write_text(c.model_dump_json()); runs.write_text(collection.model_dump_json())
    os.link(source, target)
    before = source.read_bytes()
    result = subprocess.run([sys.executable, '-m', 'lecture_copilot.asr.evaluation', str(source),
                             str(runs), '--output', str(target)], capture_output=True, text=True, check=False)
    assert result.returncode == 2 and source.read_bytes() == before


def test_checked_in_fixture_is_reproducible_and_binds_exact_pcm():
    from pathlib import Path

    project = Path(__file__).resolve().parents[1]
    build_fixture = runpy.run_path(str(project / 'tools' / 'benchmark_asr_fixture.py'))['build_fixture']
    c, runs, clips = build_fixture()
    root = project / 'benchmarks' / 'asr_evaluation'
    assert json.loads((root / 'corpus.json').read_text()) == c.model_dump(mode='json')
    assert json.loads((root / 'runs.json').read_text()) == runs.model_dump(mode='json')
    saved = json.loads((root / 'report.json').read_text())
    # Unicode database versions are intentionally recorded, not hidden. ASCII
    # fixtures have equal scores across supported Python versions.
    expected = evaluate(c, runs)
    saved.pop('unicode_version'); expected.pop('unicode_version')
    assert saved == expected
    for s in c.samples:
        assert s.audio_sha256 == hashlib.sha256(clips[s.provenance.item]).hexdigest()
    assert saved['evidence_kind'] == 'synthetic' and saved['complete_comparison'] is False

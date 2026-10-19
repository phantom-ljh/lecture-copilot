import sys

import pytest

from lecture_copilot.asr.evaluation import EvaluationCorpus, EvaluationRun, EvaluationRuns
from lecture_copilot.asr.quality import quality_gates


def evidence():
    samples = [{'sample_id': str(i), 'audio_sha256': str(i) * 64,
                'duration_seconds': 10.0, 'reference': ' '.join(['word'] * 100),
                'accent': 'synthetic', 'subject': 'physics', 'speaker_id': str(i),
                'terms': ['word'], 'provenance': {'dataset': 'invented', 'item': str(i),
                                                'permission_note': 'contract fixture'}}
               for i in (1, 2)]
    corpus = EvaluationCorpus(corpus_id='fixture', evidence_kind='synthetic', samples=samples)
    runs = EvaluationRuns(runs=[EvaluationRun(
        run_id=name, engine='fixture', model_name=name, engine_version='1',
        configuration_note='invented', predictions=[{
            'sample_id': s.sample_id, 'audio_sha256': s.audio_sha256, 'status': 'completed',
            'raw_text': s.reference, 'inference_seconds': 1.0} for s in corpus.samples])
        for name in ('baseline', 'candidate')])
    return corpus, runs


def test_group_regression_blocks_candidate_even_when_global_wer_is_good():
    corpus, runs = evidence()
    runs.runs[1].predictions[0].raw_text = 'wrong wrong ' + ' '.join(['word'] * 98)
    report = quality_gates(corpus, runs, 'baseline', 'candidate')
    assert not report['metric_gates_passed']
    assert next(c for c in report['checks'] if c['name'] == 'global-wer')['passed']
    failed = [c for c in report['checks'] if not c['passed']]
    assert len(failed) == 1
    assert failed[0]['dimension'] == 'speaker_id' and failed[0]['label'] == '1'
    assert failed[0]['measured_delta'] == pytest.approx(0.02)


def test_threshold_equality_and_metric_pass_do_not_grant_release():
    corpus, runs = evidence()
    runs.runs[1].predictions[0].raw_text = 'wrong ' + ' '.join(['word'] * 99)
    report = quality_gates(corpus, runs, 'baseline', 'candidate')
    assert report['metric_gates_passed']
    assert report['release_approved'] is False and report['evidence_kind'] == 'synthetic'


@pytest.mark.parametrize('missing', ['candidate-failure', 'terms', 'reference'])
def test_missing_evidence_never_becomes_a_perfect_score(missing):
    corpus, runs = evidence()
    if missing == 'candidate-failure':
        runs.runs[1].predictions[0] = runs.runs[1].predictions[0].model_copy(update={
            'status': 'failed', 'raw_text': None, 'inference_seconds': None})
    else:
        for sample in corpus.samples:
            sample.terms = []
            if missing == 'reference':
                sample.reference = ''
    report = quality_gates(corpus, runs, 'baseline', 'candidate')
    assert report['metric_gates_passed'] is False


def test_unrelated_failed_run_does_not_change_paired_gate():
    corpus, runs = evidence()
    other = runs.runs[1].model_copy(deep=True, update={'run_id': 'other'})
    for prediction in other.predictions:
        prediction.status, prediction.raw_text, prediction.inference_seconds = 'failed', None, None
    runs.runs.append(other)
    assert quality_gates(corpus, runs, 'baseline', 'candidate')['metric_gates_passed']


def test_mismatched_sources_and_invalid_run_selection_are_rejected():
    corpus, runs = evidence()
    for baseline, candidate in [('baseline', 'baseline'), ('absent', 'candidate')]:
        with pytest.raises(ValueError):
            quality_gates(corpus, runs, baseline, candidate)
    runs.runs[1].predictions[0].audio_sha256 = 'f' * 64
    with pytest.raises(ValueError, match='audio hash'):
        quality_gates(corpus, runs, 'baseline', 'candidate')


def test_cli_recomputes_and_does_not_overwrite_evidence(tmp_path, monkeypatch, capsys):
    from lecture_copilot.asr.quality import main
    corpus, runs = evidence()
    source, predictions, output = [tmp_path / name for name in ('corpus', 'runs', 'gate')]
    source.write_text(corpus.model_dump_json())
    predictions.write_text(runs.model_dump_json())
    monkeypatch.setattr(sys, 'argv', ['gate', str(source), str(predictions),
                                    '--baseline', 'baseline', '--candidate', 'candidate',
                                    '--output', str(output)])
    main()
    assert '"release_approved": false' in output.read_text()
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert 'PRIVATE' not in capsys.readouterr().err
    output.unlink()
    runs.runs[1].predictions[0].raw_text = 'wrong'
    predictions.write_text(runs.model_dump_json())
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1 and output.exists()

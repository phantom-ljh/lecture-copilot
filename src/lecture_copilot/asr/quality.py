"""Executable ASR metric gates; passing them never certifies product readiness."""
import argparse
import json
from pathlib import Path

from lecture_copilot.asr.evaluation import EvaluationCorpus, EvaluationRuns, evaluate, read_model


def quality_gates(corpus: EvaluationCorpus, runs: EvaluationRuns,
                  baseline_id: str, candidate_id: str) -> dict:
    # Recompute from source-bound predictions, never accept a hand-edited summary.
    runs = EvaluationRuns.model_validate_json(runs.model_dump_json())
    identifiers = [run.run_id for run in runs.runs]
    if (len(set(identifiers)) != len(identifiers) or baseline_id == candidate_id
            or baseline_id not in identifiers or candidate_id not in identifiers):
        raise ValueError('distinct existing baseline and candidate run IDs required')
    paired = EvaluationRuns(runs=[run for run in runs.runs
                                  if run.run_id in (baseline_id, candidate_id)])
    report = evaluate(corpus, paired)
    indexed = {run['run_id']: run for run in report['runs']}
    baseline, candidate = indexed[baseline_id], indexed[candidate_id]
    checks = []

    def check(name, passed, **values):
        checks.append({'name': name, 'passed': bool(passed), **values})

    check('complete-paired-coverage', report['complete_comparison'])
    totals = candidate['common_totals']
    rate = totals['wer']['error_rate']
    check('global-wer', rate is not None and rate <= 0.10,
          measured=rate, maximum=0.10)
    recall = totals['terms']['recall']
    check('grounded-term-recall', recall is not None and recall >= 0.95,
          measured=recall, minimum=0.95, expected=totals['terms']['expected'])
    for dimension in ('accent', 'subject', 'speaker_id'):
        for label, metrics in candidate['groups'][dimension].items():
            control = baseline['groups'][dimension][label]['wer']['error_rate']
            value = metrics['wer']['error_rate']
            # Empty/silence-only groups have no WER denominator. They are not a
            # perfect-scoring group and cannot clear a quantitative release gate.
            check('group-wer', value is not None and value <= 0.15,
                  dimension=dimension, label=label, measured=value, maximum=0.15)
            delta = value - control if value is not None and control is not None else None
            check('group-regression', delta is not None and delta <= 0.01 + 1e-12,
                  dimension=dimension, label=label, measured_delta=delta,
                  maximum_delta=0.01, baseline=control, candidate=value)
    return {'schema_version': '1', 'kind': 'asr_metric_gates',
            'corpus_sha256': report['corpus_sha256'], 'baseline_run_id': baseline_id,
            'evidence_kind': report['evidence_kind'],
            'candidate_run_id': candidate_id,
            'metric_gates_passed': all(item['passed'] for item in checks),
            'checks': checks, 'release_approved': False,
            'limits': ['Published references and labels are caller inputs, not verified here.',
                       'No minimum sample size or statistical confidence is established.',
                       ('Human reference/semantic review, source breadth, accounting coverage, '
                       'browser latency and endurance require separate acceptance evidence.')]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('runs', type=Path)
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--candidate', required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        report = quality_gates(read_model(args.corpus, EvaluationCorpus),
                               read_model(args.runs, EvaluationRuns), args.baseline, args.candidate)
        content = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
        if args.output:
            with args.output.open('x', encoding='utf-8') as destination:
                destination.write(content)
        else:
            print(content, end='')
    except (OSError, ValueError):
        parser.exit(2, 'quality check failed: invalid inputs or output already exists\n')
    if not report['metric_gates_passed']:
        parser.exit(1)


if __name__ == '__main__':
    main()

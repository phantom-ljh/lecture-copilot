import copy
import json
from pathlib import Path
from typing import Literal

import pytest
from test_translation import result_data

from lecture_copilot.translation.candidate_evaluation import evaluate_pair, run_pair
from lecture_copilot.translation.models import TranslationResult, TranslationUnavailable
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.review_suite import load_suite

FIXTURE = Path(__file__).resolve().parents[1] / 'benchmarks/round4b-20261022/review-suite.json'


class CandidateResult(TranslationResult):
    engine: Literal['test-candidate'] = 'test-candidate'
    model_name: Literal['test-candidate'] = 'test-candidate'


@pytest.fixture
def setup():
    suite = load_suite(FIXTURE)
    types = {'baseline': TranslationResult, 'candidate': CandidateResult}
    fingerprints = {r: {'model_sha256': 'a' * 64, 'tokenizer_sha256': 'b' * 64,
                        'engine_version': 'fixture'} for r in types}
    return suite, {'result_types': types, 'fingerprints': fingerprints}


def entry_for(suite, index=0, role='baseline', wall=1):
    unit = suite.units[index]
    cls = TranslationResult if role == 'baseline' else CandidateResult
    result = cls.model_validate(result_data(unit.source_text))
    result.numeric_review = review_numbers(unit.source_text, result.translated_text)
    return {'role': role, 'unit_id': unit.id, 'suite_sha256': suite.sha256,
            'source_sha256': unit.source_sha256, 'cold_call': index == 0,
            'wall_seconds': wall, 'status': 'completed', 'result': result.model_dump(mode='json')}


def test_denominators_and_unmeasured_probes(setup):
    suite, kwargs = setup
    probes = [{'unit_id': suite.units[0].id, 'concept': 'depreciation',
               'target_variants': ['折旧']}]
    report = evaluate_pair(suite, [entry_for(suite)], probes=probes, **kwargs)
    base, candidate = (report['roles'][r] for r in ('baseline', 'candidate'))
    assert base['completed'] == 1 and base['not_run'] == 99
    assert base['warm_mean_seconds'] is None and base['warm_samples'] == 0
    assert base['probes_present'] == 1 and base['probes_unmeasured'] == 0
    assert candidate['not_run'] == 100 and candidate['probes_unmeasured'] == 1
    assert report['unique_units'] == 100 and report['human_reviewed'] == 0
    assert report['semantic_accuracy'] is None


def test_nearest_rank_p95_excludes_first_call(setup):
    suite, kwargs = setup
    entries = [entry_for(suite, 0, wall=1000)]
    entries += [entry_for(suite, i, wall=i) for i in range(1, 21)]
    base = evaluate_pair(suite, entries, **kwargs)['roles']['baseline']
    assert base['warm_samples'] == 20
    assert base['warm_mean_seconds'] == 10.5 and base['warm_p95_seconds'] == 19


@pytest.mark.parametrize('mutation', [
    'duplicate', 'suite', 'source', 'model', 'tokenizer', 'version', 'identity',
    'cold', 'nan', 'infinite', 'negative', 'bool', 'review', 'success-error', 'failed-result',
])
def test_tampered_receipts_rejected(setup, mutation):
    suite, kwargs = setup
    entry = entry_for(suite)
    entries = [entry]
    if mutation == 'duplicate':
        entries.append(copy.deepcopy(entry))
    elif mutation in ('suite', 'source'):
        entry[mutation + '_sha256'] = '0' * 64
    elif mutation in ('model', 'tokenizer'):
        entry['result'][mutation + '_sha256'] = '0' * 64
    elif mutation == 'version':
        entry['result']['engine_version'] = 'wrong'
    elif mutation == 'identity':
        entry['role'] = 'candidate'
    elif mutation == 'cold':
        entry['cold_call'] = False
    elif mutation in ('nan', 'infinite', 'negative', 'bool'):
        entry['wall_seconds'] = {'nan': float('nan'), 'infinite': float('inf'),
                                 'negative': -1, 'bool': True}[mutation]
    elif mutation == 'review':
        entry['result']['numeric_review'] = None
    elif mutation == 'success-error':
        entry['error_type'] = 'TranslationFailed'
    else:
        entry.update(status='failed', error_type='TranslationFailed')
    with pytest.raises(ValueError):
        evaluate_pair(suite, entries, **kwargs)


@pytest.mark.parametrize('mutation', ['missing', 'hash', 'version', 'role'])
def test_incomplete_bindings_rejected_before_services(setup, tmp_path, mutation):
    suite, kwargs = setup
    if mutation == 'missing':
        kwargs['fingerprints']['candidate'] = {}
    elif mutation == 'hash':
        kwargs['fingerprints']['candidate']['model_sha256'] = 'bad'
    elif mutation == 'version':
        kwargs['fingerprints']['candidate']['engine_version'] = ''
    else:
        del kwargs['result_types']['candidate']
    path = tmp_path / 'journal.jsonl'
    with pytest.raises(ValueError):
        run_pair(suite, dict.fromkeys(('baseline', 'candidate'), object()), path, **kwargs)
    assert not path.exists()


@pytest.mark.parametrize('variants', [[], [''], [' '], '折旧', [None]])
def test_invalid_probes_rejected(setup, variants):
    suite, kwargs = setup
    with pytest.raises(ValueError):
        evaluate_pair(suite, [], probes=[{'unit_id': suite.units[0].id,
                      'concept': 'term', 'target_variants': variants}], **kwargs)


def test_pair_alternates_and_stops_only_failing_role(setup, tmp_path):
    suite, kwargs = setup
    order = []

    class Service:
        def __init__(self, role):
            self.role = role

        def translate(self, text):
            order.append(self.role)
            if self.role == 'candidate':
                raise TranslationUnavailable('private path')
            return TranslationResult.model_validate(result_data(text))

    path = tmp_path / 'journal.jsonl'
    services = {role: Service(role) for role in ('baseline', 'candidate')}
    run_pair(suite, services, path, **kwargs)
    assert order[:6] == ['baseline', 'candidate', 'candidate', 'baseline', 'baseline', 'candidate']
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(entries) == 103 and 'private path' not in path.read_text()
    report = evaluate_pair(suite, entries, **kwargs)
    assert report['roles']['baseline']['completed'] == 100
    assert report['roles']['candidate']['failed'] == 3
    assert report['roles']['candidate']['not_run'] == 97
    previous = path.read_bytes()
    with pytest.raises(FileExistsError):
        run_pair(suite, services, path, **kwargs)
    assert path.read_bytes() == previous and len(order) == 103


def test_wrong_source_aborts_preserving_prior_checkpoint(setup, tmp_path):
    suite, kwargs = setup

    class Service:
        def __init__(self, wrong=False):
            self.wrong = wrong

        def translate(self, text):
            cls = CandidateResult if self.wrong else TranslationResult
            return cls.model_validate(result_data('changed' if self.wrong else text))

    path = tmp_path / 'journal.jsonl'
    with pytest.raises(ValueError):
        run_pair(suite, {'baseline': Service(), 'candidate': Service(True)}, path, **kwargs)
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(entries) == 1 and entries[0]['role'] == 'baseline'
    assert evaluate_pair(suite, entries, **kwargs)['roles']['candidate']['not_run'] == 100


def test_budget_is_checked_between_roles(setup, tmp_path, monkeypatch):
    suite, kwargs = setup
    clock = iter([0, 0, 0, 2, 2])
    monkeypatch.setattr('lecture_copilot.translation.candidate_evaluation.time.monotonic',
                        lambda: next(clock))

    class Service:
        def translate(self, text):
            return TranslationResult.model_validate(result_data(text))

    path = tmp_path / 'journal.jsonl'
    run_pair(suite, {'baseline': Service(), 'candidate': object()}, path,
             budget_seconds=1, **kwargs)
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(entries) == 1 and entries[0]['wall_seconds'] == 2


def test_distinct_candidate_identity_roundtrips(setup, tmp_path):
    suite, kwargs = setup

    class Service:
        def __init__(self, cls):
            self.cls = cls

        def translate(self, text):
            return self.cls.model_validate(result_data(text))

    path = tmp_path / 'journal.jsonl'
    run_pair(suite, {r: Service(cls) for r, cls in kwargs['result_types'].items()}, path, **kwargs)
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    report = evaluate_pair(suite, entries, **kwargs)
    assert all(r['completed'] == 100 for r in report['roles'].values())
    assert report['unique_units'] == 100
    with pytest.raises(ValueError):
        TranslationResult.model_validate(entries[1]['result'])

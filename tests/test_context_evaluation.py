import copy
import json
from pathlib import Path

import pytest
from test_translation import result_data

from lecture_copilot.translation.candidate_evaluation import evaluate_pair
from lecture_copilot.translation.context_evaluation import context_batch, context_probes
from lecture_copilot.translation.models import TranslationResult
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.review_suite import digest, load_suite

FIXTURE = Path(__file__).resolve().parents[1] / 'benchmarks/round4b-20261022/review-suite.json'


def test_context_preserves_five_sources_and_binds_parent_and_order():
    suite = load_suite(FIXTURE)
    batch = context_batch(suite)
    assert len(batch.units) == 20
    assert batch.units[0].source_text == ' '.join(u.source_text for u in suite.units[:5])
    assert batch.units[0].sentence_ids == tuple(u.id for u in suite.units[:5])
    assert batch.parent_suite_sha256 == suite.sha256 and batch.sha256 != suite.sha256
    changed = copy.deepcopy(suite)
    changed.summary_windows[0].unit_ids.reverse()
    assert context_batch(changed).sha256 != batch.sha256
    changed.units[0].source_text = 'invented'
    with pytest.raises(ValueError):
        context_batch(changed)


def test_probes_remain_distinct_but_only_claim_window_presence():
    suite = load_suite(FIXTURE)
    probes = [{'unit_id':u.id,'concept':'same term','target_variants':['词']}
              for u in suite.units[:2]]
    converted = context_probes(suite, probes)
    assert converted[0]['unit_id'] == converted[1]['unit_id'] == 'uniform_motion'
    assert converted[0]['concept'] != converted[1]['concept']
    converted[0]['target_variants'].append('new')
    assert probes[0]['target_variants'] == ['词']


def test_oversized_context_rejected_before_inference():
    suite = load_suite(FIXTURE)
    for unit in suite.units[:5]:
        unit.source_text = 'x' * 2000
        unit.source_sha256 = digest(unit.source_text)
    with pytest.raises(ValueError):
        context_batch(suite)


def test_pair_evaluator_uses_twenty_window_denominator_and_rejects_wrong_source():
    batch = context_batch(load_suite(FIXTURE))
    unit = batch.units[0]
    data = result_data(unit.source_text)
    data['numeric_review'] = review_numbers(unit.source_text, data['translated_text']).model_dump()
    entry = {'role':'baseline','unit_id':unit.id,'suite_sha256':batch.sha256,
             'source_sha256':unit.source_sha256,'status':'completed','result':data,
             'cold_call':True,'wall_seconds':1}
    kwargs = {'result_types':dict.fromkeys(('baseline','candidate'),TranslationResult),
              'fingerprints':{r:{k:data[k] for k in ('model_sha256','tokenizer_sha256','engine_version')}
                              for r in ('baseline','candidate')}}
    report = evaluate_pair(batch,[entry],**kwargs)
    assert report['unique_units'] == 20 and report['roles']['baseline']['not_run'] == 19
    assert report['roles']['candidate']['not_run'] == 20
    bad = json.loads(json.dumps(entry))
    bad['source_sha256'] = '0'*64
    with pytest.raises(ValueError):
        evaluate_pair(batch,[bad],**kwargs)

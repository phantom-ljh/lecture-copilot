import copy
import json
from pathlib import Path

import pytest
from test_translation import result_data

from lecture_copilot.translation.models import TranslationResult, TranslationUnavailable
from lecture_copilot.translation.review_suite import (
    ReviewSuite,
    build_report,
    load_suite,
    run_suite,
)

FIXTURE = Path(__file__).resolve().parents[1] / 'benchmarks/round4b-20261022/review-suite.json'


def test_frozen_suite_and_empty_report_keep_all_denominators():
    suite = load_suite(FIXTURE)
    report = build_report(suite, [])
    assert report['not_run'] == 100 and report['completed'] == report['failed'] == 0
    assert len(report['summary_windows']) == 20
    assert report['semantic_accuracy'] is None and report['human_reviewed'] == 0
    assert all(len(w['evidence']) == 5 and w['model_output'] is None
               for w in report['summary_windows'])


@pytest.mark.parametrize('mutation', ['hash', 'duplicate', 'coverage', 'domain'])
def test_invalid_suite_rejected_before_native_calls(mutation):
    data = json.loads(FIXTURE.read_text())
    if mutation == 'hash':
        data['units'][0]['source_text'] += ' changed'
    elif mutation == 'duplicate':
        data['units'][1] = copy.deepcopy(data['units'][0])
    elif mutation == 'coverage':
        data['summary_windows'][0]['unit_ids'][0] = 'missing'
    else:
        data['summary_windows'][0]['domain'] = 'general'
    with pytest.raises(ValueError):
        ReviewSuite.model_validate(data)


def test_unavailable_backend_is_bounded_and_failures_have_no_fake_output(tmp_path):
    class Unavailable:
        def translate(self, text):
            raise TranslationUnavailable('PRIVATE detail')
    suite = load_suite(FIXTURE)
    path = tmp_path / 'journal.jsonl'
    run_suite(suite, Unavailable(), path)
    assert 'PRIVATE' not in path.read_text()
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    report = build_report(suite, entries)
    assert report['failed'] == 3 and report['not_run'] == 97
    with pytest.raises(FileExistsError):
        run_suite(suite, Unavailable(), path)
    with pytest.raises(ValueError):
        build_report(suite, entries + entries[:1])


def test_receipts_bind_exact_source_and_suite(tmp_path):
    class Fixture:
        def translate(self, text):
            return TranslationResult.model_validate(result_data(text))
    suite = load_suite(FIXTURE)
    path = tmp_path / 'journal.jsonl'
    run_suite(suite, Fixture(), path)
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert build_report(suite, entries)['completed'] == 100
    bad = copy.deepcopy(entries)
    bad[0]['result'] = bad[1]['result']
    with pytest.raises(ValueError):
        build_report(suite, bad)
    bad = copy.deepcopy(entries)
    bad[0]['suite_sha256'] = '0' * 64
    with pytest.raises(ValueError):
        build_report(suite, bad)


def test_changed_provider_source_aborts_without_recording_success(tmp_path):
    class Wrong:
        def translate(self, text):
            return TranslationResult.model_validate(result_data('wrong source'))
    path = tmp_path / 'journal.jsonl'
    with pytest.raises(ValueError):
        run_suite(load_suite(FIXTURE), Wrong(), path)
    assert path.read_text() == ''


def test_context_comparison_rejects_changed_members_and_receipts():
    from lecture_copilot.translation.quality import review_numbers
    from lecture_copilot.translation.review_suite import digest, validate_context_entries
    suite = load_suite(FIXTURE)
    window = suite.summary_windows[0]
    text = ' '.join(unit.source_text for unit in suite.units[:5])
    result = result_data(text)
    result['numeric_review'] = review_numbers(text, result['translated_text']).model_dump()
    entry = {'window_id': window.id, 'suite_sha256': suite.sha256,
             'unit_ids': window.unit_ids, 'source_text': text, 'source_sha256': digest(text),
             'status': 'completed', 'result': result}
    assert validate_context_entries(suite, [entry]) == [entry]
    for key, value in [('source_text', 'changed'), ('unit_ids', list(reversed(window.unit_ids))),
                       ('source_sha256', 'wrong'), ('suite_sha256', 'wrong')]:
        with pytest.raises(ValueError):
            validate_context_entries(suite, [{**entry, key: value}])
    with pytest.raises(ValueError):
        validate_context_entries(suite, [entry, entry])

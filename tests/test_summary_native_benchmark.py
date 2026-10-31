import json

import pytest

from lecture_copilot.summaries.models import SummaryOutput, SummaryTimeout, SummaryUnavailable
from tools.benchmark_summary_native import report, run


def suite(tmp_path, count=4):
    path = tmp_path / 'suite.json'
    path.write_text(json.dumps([{'id': str(i), 'sentences': ['A value is 6.']} for i in range(count)]))
    return path


class Success:
    def __init__(self, *args):
        pass

    def summarize(self, source):
        return SummaryOutput(input_sha256=source.sha256, draft={'points': [
            {'text': '数值为6。', 'citations': ['0:0']}]}, engine='test', model_name='test',
            request_sha256=source.sha256, inference_seconds=0)


def test_receipts_bind_sources_and_refuse_overwrite(tmp_path):
    output = tmp_path / 'run'; source = suite(tmp_path)
    result = run(source, output, 'http://127.0.0.1:8088/v1/chat/completions', 'test', service_factory=Success)
    assert result['planned'] == result['completed'] == 4
    assert result['semantic_accuracy'] is None
    rows = [json.loads(x) for x in (output / 'events.jsonl').read_text().splitlines()]
    assert [x['event'] for x in rows] == ['started', 'finished'] * 4
    assert rows[0]['source']['segments'][0]['text'] == 'A value is 6.'
    assert len(rows[0]['request_sha256']) == 64
    with pytest.raises(FileExistsError):
        run(source, output, 'http://127.0.0.1:8088/v1/chat/completions', 'test', service_factory=Success)


def test_three_failures_keep_unattempted_denominator(tmp_path):
    class Failure(Success):
        def summarize(self, source):
            raise SummaryTimeout
    result = run(suite(tmp_path), tmp_path / 'run', 'http://127.0.0.1:8088/v1/chat/completions',
                 'test', service_factory=Failure)
    assert (result['attempted'], result['failed'], result['not_run']) == (3, 3, 1)
    assert result['completed_mean_seconds'] is None


def test_interrupted_call_and_partial_tail_are_not_success(tmp_path):
    class Crash(Success):
        def summarize(self, source):
            raise KeyboardInterrupt
    output = tmp_path / 'run'
    with pytest.raises(KeyboardInterrupt):
        run(suite(tmp_path), output, 'http://127.0.0.1:8088/v1/chat/completions', 'test', service_factory=Crash)
    with (output / 'events.jsonl').open('ab') as handle:
        handle.write(b'{"event":')
    result = report(output)
    assert (result['completed'], result['unfinished'], result['not_run']) == (0, 1, 3)
    assert result['incomplete_tail_bytes'] == 9


def test_invalid_endpoint_does_not_create_output(tmp_path):
    output = tmp_path / 'run'
    with pytest.raises(SummaryUnavailable):
        run(suite(tmp_path), output, 'https://example.com', 'test')
    assert not output.exists()


def test_experimental_recipe_preserves_originals_and_scopes_hints():
    from lecture_copilot.summaries.provider import chat_payload
    from tools.benchmark_summary_native import make_source
    from tools.summary_recipe_candidate import payload
    source = make_source({'id': 'scope', 'sentences': [
        'The discount rate is 8 percent.', 'Spring semester starts in April.',
        'The ideal spring stores energy.']}, 'a' * 64)
    original = source.model_dump_json()
    normal = json.loads(chat_payload(source, 'test'))
    candidate = json.loads(payload(chat_payload, source, 'test'))
    user = json.loads(candidate['messages'][1]['content'])
    assert user['segments'] == json.loads(normal['messages'][1]['content'])['segments']
    assert [h['id'] for h in user['terminology_hints']] == ['0:0', '0:2']
    assert candidate['response_format'] == normal['response_format']
    assert source.model_dump_json() == original
    assert chat_payload(source, 'test') != payload(chat_payload, source, 'test')



def test_recipe_switch_is_idempotent_and_restores_baseline():
    from lecture_copilot.summaries import provider, service
    from tools import benchmark_summary_native as benchmark
    source = benchmark.make_source({'id': 'terms', 'sentences': ['The discount rate is 6 percent.']}, 'b' * 64)
    original = benchmark.BASE_CHAT_PAYLOAD(source, 'test')
    try:
        benchmark.apply_recipe('scoped-terms-experiment')
        first = benchmark.chat_payload(source, 'test')
        benchmark.apply_recipe('scoped-terms-experiment')
        assert first == benchmark.chat_payload(source, 'test')
        assert first != original
        benchmark.apply_recipe('baseline')
        assert benchmark.chat_payload(source, 'test') == original
        assert provider.chat_payload is service.chat_payload is benchmark.BASE_CHAT_PAYLOAD
    finally:
        benchmark.apply_recipe('baseline')


@pytest.mark.parametrize('mutation', ['duplicate_start', 'duplicate_end', 'orphan_end', 'case_id', 'negative_time'])
def test_corrupt_journal_cannot_report_success(tmp_path, mutation):
    output = tmp_path / 'run'
    run(suite(tmp_path, 1), output, 'http://127.0.0.1:8088/v1/chat/completions', 'test', service_factory=Success)
    journal = output / 'events.jsonl'
    rows = [json.loads(x) for x in journal.read_text().splitlines()]
    if mutation == 'duplicate_start': rows.insert(1, rows[0])
    if mutation == 'duplicate_end': rows.append(rows[-1])
    if mutation == 'orphan_end': rows = rows[1:]
    if mutation == 'case_id': rows[-1]['case_id'] = 'another-window'
    if mutation == 'negative_time': rows[-1]['wall_seconds'] = -1
    journal.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    with pytest.raises(ValueError):
        report(output)

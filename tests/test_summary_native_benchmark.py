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

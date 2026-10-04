import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from html.parser import HTMLParser

import pytest
from test_asr_collect import Provider, execute, inputs  # noqa: F401 - shared PCM/collector fixture

from lecture_copilot.asr import compare as module
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, AudioError
from lecture_copilot.asr.compare import compare
from lecture_copilot.asr.evaluation import EvaluationRuns, evaluate, read_model


@pytest.fixture
def collected(inputs, tmp_path):  # noqa: F811 - imported pytest fixture
    first = inputs[3]
    execute(inputs, Provider({'0.wav': ASRFailed('private')}))
    second = tmp_path / 'second'
    plan = inputs[4].model_copy(update={'run_id': 'two'})
    execute((*inputs[:3], second, plan), Provider({'1.wav': ASRTimeout('private')}))
    return inputs[:3], [first, second], tmp_path / 'comparison'


def run(collected):
    args, collections, output = collected
    return compare(*args, collections, output)


def test_verified_comparison_fair_intersection_and_original_exports(collected):
    report = run(collected)
    args, collections, output = collected
    combined = read_model(output / 'runs.json', EvaluationRuns)
    expected = evaluate(args[0], combined)
    assert {key: report[key] for key in expected} == expected
    assert report['common_sample_ids'] == ['sample-2']
    assert report['excluded_sample_ids'] == ['sample-0', 'sample-1']
    assert report['complete_comparison'] is False
    assert [r['coverage'] for r in report['runs']] == [
        {'completed': 2, 'failed': 1, 'timeout': 0, 'total': 3, 'completion_rate': 2 / 3},
        {'completed': 2, 'failed': 0, 'timeout': 1, 'total': 3, 'completion_rate': 2 / 3}]
    assert all(r['common_totals']['wer']['error_rate'] == 0 for r in report['runs'])
    assert combined.runs[0].predictions[1].raw_text == ' original text '
    assert len(report['collection_evidence'][0]['receipt_sha256']) == 3
    assert report['collection_evidence'][1]['failures'] == [{'sample_id': 'sample-1', 'error_code': 'timeout'}]
    assert json.loads((output / 'report.json').read_text()) == report
    assert 'original text' not in (output / 'comparison.html').read_text()
    assert 'original text' not in (output / 'report.json').read_text()
    assert str(collections[0]) not in (output / 'report.json').read_text()
    before = [(p / 'receipts.sqlite3').read_bytes() for p in collections]
    assert run(collected) == report
    assert [(p / 'receipts.sqlite3').read_bytes() for p in collections] == before


def mutate(directory, table, change):
    with sqlite3.connect(directory / 'receipts.sqlite3') as db:
        data = json.loads(db.execute(f'SELECT data FROM {table} LIMIT 1').fetchone()[0])
        change(data)
        blob = json.dumps(data).encode()
        db.execute(f'UPDATE {table} SET data=?,sha256=?' + (' WHERE sequence=0' if table == 'receipts' else ''),
                   (blob, hashlib.sha256(blob).hexdigest()))


@pytest.mark.parametrize('case', ['checksum', 'model', 'header_checksum', 'header_id', 'header_budget',
                                 'missing', 'gap', 'duplicate_id', 'corpus', 'mapping', 'audio'])
def test_invalid_or_changed_evidence_never_creates_outputs(collected, case):
    args, directories, output = collected
    if case in ('checksum', 'header_checksum', 'header_id', 'header_budget', 'missing', 'gap'):
        sql = {
            'checksum': "UPDATE receipts SET sha256='bad' WHERE sequence=0",
            'header_checksum': "UPDATE header SET sha256='bad'",
            'header_id': 'DROP TABLE header',
            'header_budget': 'UPDATE header SET data=zeroblob(262145)',
            'missing': 'DELETE FROM receipts WHERE sequence=2',
            'gap': 'DELETE FROM receipts WHERE sequence=1',
        }[case]
        with sqlite3.connect(directories[0] / 'receipts.sqlite3') as db:
            db.execute(sql)
    elif case == 'model':
        mutate(directories[1], 'receipts', lambda d: d['result'].update(model_name='wrong'))
    elif case == 'duplicate_id':
        mutate(directories[1], 'header', lambda d: d['plan'].update(run_id='one'))
    elif case == 'corpus':
        args[0].samples[0].subject = 'changed'
    elif case == 'mapping':
        args[1].files.reverse()
    else:
        (args[2] / '0.wav').write_bytes(b'changed')
    with pytest.raises((ValueError, sqlite3.Error, AudioError)):
        run(collected)
    assert not output.exists()


def test_derived_exports_are_not_authoritative(collected):
    for directory in collected[1]:
        (directory / 'runs.json').write_text('false evidence')
        (directory / 'report.json').unlink()
        (directory / 'evidence.jsonl').unlink()
    assert run(collected)['common_sample_ids'] == ['sample-2']


@pytest.mark.parametrize('case', ['same', 'symlink', 'hardlink', 'too_few', 'too_many'])
def test_duplicate_database_and_collection_bounds(collected, tmp_path, case):
    args, directories, output = collected
    if case == 'same':
        selected = [directories[0], directories[0]]
    elif case in ('symlink', 'hardlink'):
        alias = tmp_path / 'alias'; alias.mkdir()
        source = directories[0] / 'receipts.sqlite3'; target = alias / source.name
        if case == 'symlink':
            target.symlink_to(source)
        else:
            os.link(source, target)
        selected = [directories[0], alias]
    else:
        selected = directories[:1] if case == 'too_few' else directories * 5
    with pytest.raises(ValueError):
        compare(*args, selected, output)
    assert not output.exists()


@pytest.mark.parametrize('case', ['source', 'source_child', 'source_parent', 'audio', 'foreign', 'symlink', 'hardlink'])
def test_protect_source_directories_and_existing_output(collected, tmp_path, case):
    args, directories, output = collected
    if case == 'source':
        output = directories[0]
    elif case == 'source_child':
        output = directories[0] / 'child'
    elif case == 'source_parent':
        output = directories[0].parent
    elif case == 'audio':
        output = args[2] / 'child'
    else:
        output.mkdir()
        if case == 'foreign':
            (output / 'important.txt').write_text('keep')
        elif case == 'symlink':
            (output / 'runs.json').symlink_to(directories[0] / 'runs.json')
        else:
            os.link(directories[0] / 'runs.json', output / 'runs.json')
    before = [(p / 'receipts.sqlite3').read_bytes() for p in directories]
    with pytest.raises(ValueError):
        compare(*args, directories, output)
    assert [(p / 'receipts.sqlite3').read_bytes() for p in directories] == before
    assert not (output / 'comparison.html').exists()


def test_locked_output_fails_promptly_and_can_retry(collected):
    run(collected)
    with module.collection_lock(collected[2]), pytest.raises(sqlite3.OperationalError):
        run(collected)
    assert run(collected)['common_sample_ids'] == ['sample-2']


def test_full_validation_and_size_budget_before_exports(collected, monkeypatch):
    monkeypatch.setattr(module, 'MAX_INPUT_BYTES', 1)
    with pytest.raises(ValueError):
        run(collected)
    assert not collected[2].exists()
    monkeypatch.undo()
    monkeypatch.setattr(module, 'MAX_DATABASE_BYTES', 1)
    with pytest.raises(ValueError):
        run(collected)
    assert not collected[2].exists()


def test_empty_intersection_shows_unscored_not_zero_accuracy(collected):
    directories = collected[1]
    # Replace the only shared success with an explicit failed outcome.
    with sqlite3.connect(directories[0] / 'receipts.sqlite3') as db:
        data = json.loads(db.execute('SELECT data FROM receipts WHERE sequence=2').fetchone()[0])
        data.update(status='failed', error_code='asr_failed', result=None)
        blob = json.dumps(data).encode()
        db.execute('UPDATE receipts SET data=?,sha256=? WHERE sequence=2', (blob, hashlib.sha256(blob).hexdigest()))
    report = run(collected)
    assert report['common_sample_ids'] == []
    assert all(r['common_totals']['wer']['error_rate'] is None for r in report['runs'])
    assert 'N/A' in (collected[2] / 'comparison.html').read_text()


class Tags(HTMLParser):
    def __init__(self):
        super().__init__(); self.tags = []; self.attributes = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag); self.attributes.extend(attrs)


def test_html_all_labels_escaped_and_no_active_content(collected):
    report = run(collected)
    malicious = '</pre><script>alert(1)</script><img src="https://bad" onerror="alert(2)">'
    report['corpus_id'] = malicious
    report['source_manifest'][0]['provenance']['permission_note'] = malicious
    report['runs'][0]['run_id'] = malicious
    report['runs'][0]['model_name'] = malicious
    report['runs'][0]['groups']['accent'][malicious] = report['runs'][0]['common_totals'] | {'corpus_sample_count': 3}
    report['collection_evidence'][0]['plan']['configuration_note'] = malicious
    html = module.render_html(report)
    parser = Tags(); parser.feed(html)
    assert 'script' not in parser.tags and 'img' not in parser.tags
    assert not any(key.startswith('on') for key, _ in parser.attributes)
    assert '&lt;script&gt;' in html and "script-src 'none'" in html


def test_cli_success_and_private_failure_and_input_guard(collected, tmp_path):
    args, directories, output = collected
    corpus = tmp_path / 'corpus.json'; mapping = tmp_path / 'audio.json'
    corpus.write_text(args[0].model_dump_json()); mapping.write_text(args[1].model_dump_json())
    command = [sys.executable, '-m', 'lecture_copilot.asr.compare', str(corpus), str(mapping),
               *map(str, directories), '--audio-root', str(args[2]), '--output-dir', str(output)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0 and 'comparison.html' in result.stdout
    command[5] = str(tmp_path / 'SECRET_PRIVATE_PATH')
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and 'SECRET_PRIVATE_PATH' not in result.stderr and result.stdout == ''
    command[5] = str(directories[0]); command[-1] = str(tmp_path)
    before = corpus.read_bytes()
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and corpus.read_bytes() == before


def test_two_distinct_models_measured_timing_and_weighted_errors(inputs, tmp_path):  # noqa: F811
    class OtherModel(Provider):
        def transcribe(self, *args):
            result = super().transcribe(*args)
            result.model_name = 'other'; result.model_sha256 = 'c' * 64
            result.raw_text = ' original '; result.segments[0].text = ' original '
            result.inference_seconds = .05
            return result
    execute(inputs, Provider())
    plan = inputs[4].model_copy(update={'run_id': 'other', 'model_name': 'other',
                                      'model_sha256': 'c' * 64, 'assets_sha256': 'd' * 64})
    second = tmp_path / 'other'
    ticks = iter([0., .5, 1., 1.5, 2., 2.5])
    execute((*inputs[:3], second, plan), OtherModel(), clock=lambda: next(ticks))
    report = compare(*inputs[:3], [inputs[3], second], tmp_path / 'compared')
    assert report['complete_comparison'] and len(report['common_sample_ids']) == 3
    totals = report['runs'][1]['common_totals']
    assert totals['wer']['error_rate'] == .5 and totals['wer']['deletions'] == 3
    assert totals['terms']['recall'] == 0
    assert totals['inference_seconds'] == pytest.approx(.15)
    assert totals['real_time_factor'] == pytest.approx(.15 / sum(s.duration_seconds for s in inputs[0].samples))
    assert report['collection_evidence'][1]['service_call_seconds_all_outcomes'] == 1.5
    assert report['collection_evidence'][1]['plan']['assets_sha256'] == 'd' * 64


def test_interrupted_atomic_export_preserves_prior_file_and_retry(collected, monkeypatch):
    run(collected)
    output = collected[2]; before = (output / 'runs.json').read_bytes()
    original = module.atomic_text

    def fail(path, lines):
        def interrupted():
            yield 'partial'
            raise OSError('private export failure')
        original(path, interrupted())
    monkeypatch.setattr(module, 'atomic_text', fail)
    with pytest.raises(OSError):
        run(collected)
    assert (output / 'runs.json').read_bytes() == before
    assert not list(output.glob('collection-export-*.tmp'))
    monkeypatch.undo()
    orphan = output / 'collection-export-orphan.tmp'; orphan.write_text('partial')
    assert run(collected)['common_sample_ids'] == ['sample-2']
    assert not orphan.exists()

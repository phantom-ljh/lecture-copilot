import json
import os
import sqlite3
import subprocess
import sys

import pytest
from test_asr_collect import Provider, execute
from test_asr_collect import inputs as fixture_inputs

from lecture_copilot.asr.audio import ASRFailed, ASRTimeout
from lecture_copilot.asr.compare import compare

inputs = fixture_inputs


def report(inputs, tmp_path, times=(.25, 0., 0.), outcomes=None):
    ticks = iter(t for duration in times for t in (0., duration))
    provider = Provider(outcomes)
    execute(inputs, provider, clock=lambda: next(ticks))
    corpus, mapping, root, collection, _ = inputs
    before = (collection / 'receipts.sqlite3').read_bytes()
    result = compare(corpus, mapping, root, [collection], tmp_path / 'report', single_run=True)
    assert (collection / 'receipts.sqlite3').read_bytes() == before
    assert len(provider.calls) == 3
    return result


def test_measured_all_call_costs_do_not_hide_bursts_with_good_average_rtf(inputs, tmp_path):
    result = report(inputs, tmp_path)
    timing = result['processing_timing'][0]
    assert timing['scope'] == 'verified_asr_collection_service_calls'
    assert timing['native_readiness_verified'] is False and timing['observed_live_capture'] is False
    assert timing['service_call_seconds_all_outcomes'] == .25
    assert timing['service_call_real_time_factor_all_outcomes'] < 1
    assert timing['service_call_seconds_p50_all_outcomes'] == 0
    assert timing['service_call_seconds_p95_all_outcomes'] == .25
    assert timing['service_call_seconds_first_sample'] == .25
    replay = timing['serial_replay']
    assert replay['translation_and_summary_included'] is False
    assert replay['max_queue_wait_seconds'] == pytest.approx(.25 - inputs[0].samples[1].duration_seconds)
    assert replay['drain_seconds_after_last_audio'] == pytest.approx(.25 - sum(s.duration_seconds for s in inputs[0].samples[1:]))
    rows = replay['samples']
    assert [r['sample_id'] for r in rows] == ['sample-0', 'sample-1', 'sample-2']
    assert rows[0]['simulated_arrival_seconds'] == .1
    assert rows[0]['simulated_result_delay_seconds'] == pytest.approx(.25)
    assert json.loads((tmp_path / 'report/report.json').read_text()) == result


def test_failed_and_timeout_calls_consume_measured_and_simulated_time(inputs, tmp_path):
    result = report(inputs, tmp_path, (1., 2., .5), {'0.wav': ASRFailed('secret'), '1.wav': ASRTimeout('secret')})
    timing = result['processing_timing'][0]
    assert timing['failed_or_timeout_service_seconds'] == 3
    assert timing['service_call_seconds_all_outcomes'] == 3.5
    assert timing['service_call_seconds_p95_all_outcomes'] == 2
    assert timing['service_call_seconds_p95_completed'] == .5
    assert [r['status'] for r in timing['serial_replay']['samples']] == ['failed', 'timeout', 'completed']
    assert timing['serial_replay']['max_result_delay_seconds'] > 3
    assert result['runs'][0]['coverage']['completion_rate'] == 1 / 3
    serialized = json.dumps(result)
    assert 'secret' not in serialized and 'original text' not in serialized


def test_no_success_has_no_successful_latency_or_provider_time(inputs, tmp_path):
    result = report(inputs, tmp_path, (0., 0., 0.), {f'{i}.wav': ASRFailed('failure') for i in range(3)})
    timing = result['processing_timing'][0]
    assert timing['service_call_seconds_p95_completed'] is None
    assert timing['provider_inference_seconds_completed'] is None
    assert timing['serial_replay']['max_queue_wait_seconds'] == 0
    assert result['runs'][0]['coverage']['completed'] == 0
    assert 'N/A' in (tmp_path / 'report/comparison.html').read_text()


@pytest.mark.parametrize('case', ['checksum', 'incomplete', 'negative', 'nonfinite'])
def test_single_run_uses_authoritative_bounded_receipt_checks(inputs, tmp_path, case):
    execute(inputs, Provider())
    with sqlite3.connect(inputs[3] / 'receipts.sqlite3') as db:
        if case == 'checksum': db.execute("UPDATE receipts SET sha256='wrong' WHERE sequence=0")
        elif case == 'incomplete': db.execute('DELETE FROM receipts WHERE sequence=2')
        else:
            import hashlib
            data = json.loads(db.execute('SELECT data FROM receipts WHERE sequence=0').fetchone()[0])
            data['service_call_seconds'] = -1. if case == 'negative' else float('inf')
            blob = json.dumps(data).encode()
            db.execute('UPDATE receipts SET data=?,sha256=? WHERE sequence=0', (blob, hashlib.sha256(blob).hexdigest()))
    with pytest.raises(ValueError):
        compare(*inputs[:3], [inputs[3]], tmp_path / 'invalid', single_run=True)
    assert not (tmp_path / 'invalid').exists()


def test_offline_report_escapes_labels_and_preserves_source_configuration(inputs, tmp_path):
    inputs[4].configuration_note = '<script>private-label</script>'
    result = report(inputs, tmp_path)
    html = (tmp_path / 'report/comparison.html').read_text()
    assert '<script>' not in html and '&lt;script&gt;private-label&lt;/script&gt;' in html
    assert 'simulation' in html and 'No pass/fail recommendation' in html
    assert 'translation' in html and 'First-sample time is not proof of a cold start' in html
    assert result['collection_evidence'][0]['plan']['configuration_note'] == '<script>private-label</script>'
    assert str(inputs[2]) not in html
    assert 'original text' not in html


def test_cli_reads_one_collection_without_native_imports_or_inference(inputs, tmp_path):
    execute(inputs, Provider())
    corpus, mapping, root, collection, _ = inputs
    for name, model in [('corpus.json', corpus), ('files.json', mapping)]:
        (tmp_path / name).write_text(model.model_dump_json())
    code = """from lecture_copilot.asr.readiness import main
import sys
main()
assert not any(n in sys.modules for n in ['faster_whisper','ctranslate2','torch','numpy','docling'])
"""
    args = [str(tmp_path / 'corpus.json'), str(tmp_path / 'files.json'), str(collection),
            '--audio-root', str(root), '--output-dir', str(tmp_path / 'cli-report')]
    result = subprocess.run([sys.executable, '-c', code, *args], capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'live readiness not certified' in result.stdout
    assert json.loads((tmp_path / 'cli-report/report.json').read_text())['processing_timing'][0]['run_id'] == 'one'
    failed = subprocess.run([sys.executable, '-m', 'lecture_copilot.asr.readiness', 'private-secret', *args[1:]],
        env=os.environ.copy(), capture_output=True, text=True, check=False, timeout=15)
    assert failed.returncode == 2 and 'private-secret' not in failed.stdout + failed.stderr

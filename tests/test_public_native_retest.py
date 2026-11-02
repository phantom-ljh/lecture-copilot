import hashlib
import importlib.util
from io import BytesIO
from pathlib import Path

import pytest


def module():
    spec = importlib.util.spec_from_file_location('public_retest', 'tools/run_public_native_benchmark.py')
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def test_verified_acquisition_is_reused_without_network(tmp_path):
    value = module()
    target = tmp_path/'model.bin'
    data = b'fixture'
    digest = hashlib.sha256(data).hexdigest()
    assert value.acquire('https://example.invalid', target, digest, len(data),
                         opener=lambda *a, **k: BytesIO(data)) == 'downloaded_verified'
    assert value.acquire('https://example.invalid', target, digest, len(data),
                         opener=lambda *a, **k: pytest.fail('network called')) == 'verified_cache'


@pytest.mark.parametrize('damage', ['oversize', 'hash', 'short', 'existing'])
def test_bad_or_partial_files_are_never_accepted(tmp_path, damage):
    value = module()
    target = tmp_path/'model.bin'
    if damage == 'existing':
        target.write_bytes(b'wrong')
    data = b'toolong' if damage == 'oversize' else b'x' if damage == 'short' else b'bad'
    with pytest.raises(ValueError):
        value.acquire('https://example.invalid', target, hashlib.sha256(b'yes').hexdigest(), 3,
                      opener=lambda *a, **k: BytesIO(data))
    assert not target.with_suffix('.bin.partial').exists()
    assert not target.exists() or target.read_bytes() == b'wrong'


def test_failed_acquisition_reports_blocker_without_starting_native_models(tmp_path, monkeypatch):
    import json
    value = module()
    monkeypatch.setattr(value, 'acquire', lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(value.subprocess, 'run', lambda *a, **k: pytest.fail('model started'))
    assert value.run(tmp_path) == 2
    report = json.loads((tmp_path/'retest-status.json').read_text())
    assert report['failed_stage'] == 'acquisition'
    assert not report['native_model_executed'] and not report['commercial_acceptance_verified']


def test_external_downloader_enforces_connection_and_total_budget(tmp_path, monkeypatch):
    import subprocess
    value = module()
    calls = []
    def failed(command, **kwargs):
        calls.append((command, kwargs))
        raise subprocess.CalledProcessError(28, command)
    monkeypatch.setattr(value.subprocess, 'run', failed)
    with pytest.raises(subprocess.CalledProcessError):
        value.acquire('https://example.invalid/file', tmp_path/'model.bin', 'a'*64, 10)
    command, options = calls[0]
    assert command[command.index('--connect-timeout')+1] == '15'
    assert command[command.index('--max-time')+1] == '180'
    assert options['timeout'] == 185 and options['check'] is True
    assert not (tmp_path/'model.bin').exists()


@pytest.mark.parametrize('data', [b'yes', b'too large'])
def test_redirect_allowance_does_not_relax_final_size_and_hash(tmp_path, monkeypatch, data):
    value = module()
    target = tmp_path/'config.json'
    def downloaded(command, **kwargs):
        assert command[command.index('--max-filesize') + 1] == '1048576'
        assert '--proto' in command and '--proto-redir' in command
        partial = command[command.index('--output') + 1]
        Path(partial).write_bytes(data)
    monkeypatch.setattr(value.subprocess, 'run', downloaded)
    if data == b'yes':
        assert value.acquire('https://example.invalid/config', target,
                             hashlib.sha256(b'yes').hexdigest(), 3) == 'downloaded_verified'
        assert target.read_bytes() == b'yes'
    else:
        with pytest.raises(ValueError, match='checksum mismatch'):
            value.acquire('https://example.invalid/config', target,
                          hashlib.sha256(b'yes').hexdigest(), 3)
        assert not target.exists()
    assert not target.with_suffix('.json.partial').exists()


@pytest.mark.parametrize('content', [
    '{', '{}', 'null',
    '{"scope":"native_staged_preview_loopback_tcp","status":"failed","items":[]}',
    '{"scope":"native_staged_preview_loopback_tcp","items":[{"source_binding_valid":true}]}',
    '{"scope":"native_staged_preview_loopback_tcp","items":null}',
])
def test_failed_report_alone_is_not_native_execution(tmp_path, content):
    value = module()
    (tmp_path/'baseline.json').write_text(content)
    assert not value.native_execution_recorded(tmp_path)


@pytest.mark.parametrize('seconds,expected', [(0.5, True), (0, True), (-1, False),
                                             (True, False), (float('inf'), False)])
def test_partial_run_requires_source_bound_native_timing(tmp_path, seconds, expected):
    import json
    value = module()
    (tmp_path/'aligned.json').write_text(json.dumps({
        'scope': 'native_staged_preview_loopback_tcp', 'status': 'failed',
        'items': [{'source_binding_valid': True, 'asr_result_inference_seconds': seconds}],
    }))
    assert value.native_execution_recorded(tmp_path) is expected


def test_acquisition_checkpoint_survives_interruption(tmp_path, monkeypatch):
    import json
    value = module()
    calls = []
    def interrupted(url, target, digest, size):
        snapshot = json.loads((tmp_path/'retest-status.json').read_text())
        calls.append(snapshot)
        assert snapshot['current_path'] == str(target.relative_to(tmp_path))
        if len(calls) == 2:
            raise KeyboardInterrupt
        return 'verified_cache'
    monkeypatch.setattr(value, 'acquire', interrupted)
    assert value.run(tmp_path) == 2
    report = json.loads((tmp_path/'retest-status.json').read_text())
    assert report['status'] == 'interrupted'
    assert len(report['files']) == 1
    assert report['failed_path'].endswith('model.bin')
    assert not report['native_model_executed']
    assert report['elapsed_seconds'] >= 0
    assert not (tmp_path/'retest-status.json.partial').exists()

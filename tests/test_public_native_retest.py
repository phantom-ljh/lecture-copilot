import hashlib
import importlib.util
from io import BytesIO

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
    assert command[command.index('--connect-timeout')+1] == '5'
    assert command[command.index('--max-time')+1] == '180'
    assert options['timeout'] == 185 and options['check'] is True
    assert not (tmp_path/'model.bin').exists()

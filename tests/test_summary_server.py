import hashlib
from dataclasses import replace

import pytest

from lecture_copilot import free_models, summary_server


def test_summary_hash_checks_gguf_without_model_bin(tmp_path):
    model = next(m for m in free_models.MODELS if m.id == 'summary')
    for name in model.files:
        (tmp_path / name).write_bytes(b'fixture')
    with pytest.raises(ValueError, match='unexpected_weight_hash'):
        free_models.validate_files(model, tmp_path)
    fixture = replace(model, weight_sha256=hashlib.sha256(b'fixture').hexdigest())
    assert fixture.weight_filename in free_models.validate_files(fixture, tmp_path)


def test_launch_is_pinned_cpu_loopback(tmp_path, monkeypatch):
    monkeypatch.setattr(summary_server.importlib.metadata, 'version', lambda n: '0.3.36')
    verified = []
    monkeypatch.setattr(summary_server, 'validate_files', lambda m, d: verified.append(m.id))
    args = summary_server.command(tmp_path)
    assert verified == ['summary']
    assert args[args.index('--host') + 1] == '127.0.0.1'
    assert args[args.index('--n_gpu_layers') + 1] == '0'
    assert summary_server.main(['--model-directory', str(tmp_path), '--check-only']) == 0


def test_wrong_runtime_never_launches(tmp_path, monkeypatch):
    monkeypatch.setattr(summary_server.importlib.metadata, 'version', lambda n: '0.0.0')
    monkeypatch.setattr(summary_server.os, 'execv', lambda *a: pytest.fail('must not launch'))
    assert summary_server.main(['--model-directory', str(tmp_path)]) == 1


def test_missing_model_never_launches(tmp_path, monkeypatch):
    monkeypatch.setattr(summary_server.importlib.metadata, 'version', lambda n: '0.3.36')
    monkeypatch.setattr(summary_server.os, 'execv', lambda *a: pytest.fail('must not launch'))
    assert summary_server.main(['--model-directory', str(tmp_path)]) == 1


@pytest.mark.parametrize('args', [(0,2,8192), (8088,0,8192), (8088,2,0)])
def test_invalid_runtime_bounds(tmp_path, args):
    with pytest.raises(ValueError):
        summary_server.command(tmp_path, *args)

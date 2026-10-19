"""Model-free acquisition tests: anonymous SDK boundary and failure cleanup."""
import hashlib
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from lecture_copilot import free_models as models


def fixture_model(model=models.MODELS[0]):
    return replace(model, weight_sha256=None)


def populate(model, directory):
    for name in model.files:
        (directory / name).write_bytes(b'fixture-' + name.encode())


def test_catalogue_is_offline_and_preserves_review_contract(capsys):
    assert models.main(['list', '--json']) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['account_required'] is False
    assert report['paid_service_required'] is False
    assert report['inference_tested'] is False
    assert [item['id'] for item in report['models']] == [
        'asr', 'translation', 'summary', 'asr-preview-en-experimental', 'asr-preview-en-base']
    for item in report['models']:
        assert len(item['revision']) == 40
        assert item['license'] in ('MIT', 'Apache-2.0')
        assert 'README.md' in item['files']
    assert report['models'][2]['repo'] == 'Qwen/Qwen2.5-1.5B-Instruct-GGUF'


def test_module_listing_never_imports_sdk_or_engines():
    script = """
import sys
from lecture_copilot.free_models import main
assert main(['list']) == 0
assert not any(name in sys.modules for name in
               ('huggingface_hub', 'faster_whisper', 'ctranslate2', 'sentencepiece'))
"""
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_sdk_forbids_account_credentials_and_endpoint_override(monkeypatch, tmp_path):
    calls = []
    constants = SimpleNamespace()
    monkeypatch.setenv('HF_TOKEN', 'private-token')
    monkeypatch.setenv('HF_ENDPOINT', 'https://paid.invalid')
    monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(
        constants=constants, snapshot_download=lambda **kwargs: calls.append(kwargs)))
    models.download(models.MODELS[0], tmp_path)
    assert calls == [{'repo_id': models.MODELS[0].repo,
                      'revision': models.MODELS[0].revision,
                      'allow_patterns': list(models.MODELS[0].files),
                      'local_dir': str(tmp_path), 'token': False,
                      'endpoint': 'https://huggingface.co', 'max_workers': 2}]
    assert constants.HF_HUB_DISABLE_TELEMETRY is True
    assert constants.HF_HUB_DISABLE_IMPLICIT_TOKEN is True
    assert constants.HF_HUB_DISABLE_XET is True


@pytest.mark.parametrize('template', models.MODELS, ids=lambda item: item.id)
def test_install_preserves_cards_and_records_hashes_without_sdk(tmp_path, template):
    model = fixture_model(template)
    target = tmp_path / model.id
    assert models.install(model, target, populate) == target
    report = json.loads((target / 'lecture-model.json').read_text())
    assert report['model']['revision'] == model.revision
    assert report['inference_tested'] is False
    assert report['paid_service_required'] is False
    for name in model.files:
        assert report['files'][name]['sha256'] == hashlib.sha256(
            b'fixture-' + name.encode()).hexdigest()
    assert {path.name for path in target.iterdir()} == {*model.files, 'lecture-model.json'}
    assert list(tmp_path.glob('.lecture-model-*')) == []


def test_existing_directory_is_untouched_and_download_not_started(tmp_path):
    target = tmp_path / 'model'
    target.mkdir()
    sentinel = target / 'keep.txt'
    sentinel.write_text('existing')
    def forbidden(*args):
        pytest.fail('download should not start')
    with pytest.raises(FileExistsError):
        models.install(models.MODELS[0], target, forbidden)
    assert sentinel.read_text() == 'existing'


@pytest.mark.parametrize('failure', ['missing', 'empty', 'lfs', 'hash', 'network', 'cancel'])
def test_failed_acquisition_does_not_publish_or_leave_staging(tmp_path, failure):
    model = fixture_model()
    if failure == 'hash':
        model = replace(model, weight_sha256='0' * 64)
    def broken(model, directory):
        populate(model, directory)
        weight = directory / 'model.bin'
        if failure == 'missing':
            weight.unlink()
        elif failure == 'empty':
            weight.write_bytes(b'')
        elif failure == 'lfs':
            weight.write_bytes(b'version https://git-lfs.github.com/spec/v1\n')
        elif failure == 'network':
            raise RuntimeError('private credential should not be exposed')
        elif failure == 'cancel':
            raise KeyboardInterrupt()
    with pytest.raises((ValueError, RuntimeError, KeyboardInterrupt)):
        models.install(model, tmp_path / 'model', broken)
    assert list(tmp_path.iterdir()) == []


def test_symlink_model_file_rejected(tmp_path):
    source = tmp_path / 'source'
    source.write_bytes(b'fixture')
    def symlink(model, directory):
        populate(model, directory)
        (directory / 'model.bin').unlink()
        (directory / 'model.bin').symlink_to(source)
    with pytest.raises(ValueError):
        models.install(models.MODELS[0], tmp_path / 'model', symlink)
    assert source.read_bytes() == b'fixture'


def test_concurrent_destination_is_not_overwritten(tmp_path):
    target = tmp_path / 'model'
    def concurrent(model, directory):
        populate(model, directory)
        target.mkdir()
        (target / 'other-install').write_text('keep')
    with pytest.raises(FileExistsError):
        models.install(models.MODELS[0], target, concurrent)
    assert (target / 'other-install').read_text() == 'keep'
    assert list(tmp_path.glob('.lecture-model-*')) == []


def test_publication_failure_rolls_back_own_destination(monkeypatch, tmp_path):
    def fail_move(*args):
        raise OSError('disk full')
    monkeypatch.setattr(models.shutil, 'move', fail_move)
    with pytest.raises(OSError):
        models.install(models.MODELS[0], tmp_path / 'model', populate)
    assert list(tmp_path.iterdir()) == []


def test_cli_failure_is_redacted_and_has_no_paid_fallback(monkeypatch, tmp_path, capsys):
    def failed(*args):
        raise RuntimeError('secret token + private path')
    monkeypatch.setattr(models, 'install', failed)
    assert models.main(['install', 'asr', '--directory', str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert 'secret' not in output and str(tmp_path) not in output
    assert '不会改用付费服务' in output


def test_cli_success_only_suggests_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(models, 'install', lambda *args: Path(tmp_path))
    assert models.main(['install', 'translation', '--directory', str(tmp_path)]) == 0
    assert 'LECTURE_COPILOT_TRANSLATION_MODEL_PATH' in capsys.readouterr().out
    assert models.main(['install', 'summary', '--directory', str(tmp_path)]) == 0
    assert 'llama-server' in capsys.readouterr().out

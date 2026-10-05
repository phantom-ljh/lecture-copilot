import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lecture_copilot import setup_checks
from lecture_copilot.config import Settings, settings
from lecture_copilot.doctor import main
from lecture_copilot.main import app


def configured(tmp_path, monkeypatch):
    for name in set(setup_checks.ASR_MODEL_FILES + setup_checks.TRANSLATION_MODEL_FILES):
        (tmp_path / name).write_bytes(b'fixture-not-real-model')
    monkeypatch.setattr(setup_checks, 'package_present', lambda _: True)
    monkeypatch.setattr(setup_checks.shutil, 'which', lambda _: '/fixture/ffmpeg')
    return Settings(_env_file=None, asr_model_path=tmp_path, translation_model_path=tmp_path,
                    summary_endpoint='http://127.0.0.1:8080/v1/chat/completions', summary_model_name='local')


def test_complete_setup_is_presence_only_without_exposing_paths(tmp_path, monkeypatch):
    config = configured(tmp_path, monkeypatch)
    report = setup_checks.build_report(config)
    assert all(c.available for c in report.components)
    assert not report.inference_tested and not report.server_contacted
    assert str(tmp_path) not in report.model_dump_json()
    assert 'fixture-not-real-model' not in report.model_dump_json()


def test_missing_packages_files_and_ffmpeg_have_separate_actions(tmp_path, monkeypatch):
    config = configured(tmp_path, monkeypatch)
    (tmp_path / 'tokenizer.json').unlink()
    monkeypatch.setattr(setup_checks, 'package_present', lambda name: name not in {'faster_whisper', 'sentencepiece'})
    monkeypatch.setattr(setup_checks.shutil, 'which', lambda _: None)
    report = setup_checks.build_report(config)
    asr, translation = report.components[1:3]
    assert {i.code for i in asr.issues} == {'missing_package', 'missing_model_file', 'missing_ffmpeg'}
    assert not translation.available and translation.issues[0].code == 'missing_package'
    assert report.components[0].available and report.components[3].available
    assert '.[asr]' in asr.actions[0] and '.[translation]' in translation.actions[0]


@pytest.mark.parametrize('endpoint', ['https://127.0.0.1/v1/chat/completions',
    'http://example.com/v1/chat/completions', 'http://user:secret@127.0.0.1/v1/chat/completions',
    'http://127.0.0.1/v1/chat/completions?key=secret'])
def test_invalid_summary_config_is_redacted(endpoint, monkeypatch):
    monkeypatch.setattr(setup_checks, 'package_present', lambda _: False)
    config = Settings(_env_file=None, summary_endpoint=endpoint, summary_model_name='private-route')
    report = setup_checks.build_report(config)
    assert not report.components[3].available
    assert endpoint not in report.model_dump_json() and 'private-route' not in report.model_dump_json()


def test_check_failures_never_leak_exception_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_checks.importlib.util, 'find_spec', lambda _: (_ for _ in ()).throw(ValueError('secret')))
    assert not setup_checks.package_present('fixture')
    monkeypatch.setattr(Path, 'is_file', lambda _: (_ for _ in ()).throw(PermissionError('private-path')))
    issues = setup_checks.model_issues(tmp_path, ('model.bin',))
    assert issues[0].code == 'unreadable_model_path' and 'private-path' not in issues[0].message


def test_setup_endpoint_is_no_store_and_matches_asr_control(tmp_path, monkeypatch):
    config = configured(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, 'asr_model_path', config.asr_model_path)
    monkeypatch.setattr(settings, 'summary_endpoint', config.summary_endpoint)
    monkeypatch.setattr(settings, 'summary_model_name', config.summary_model_name)
    with TestClient(app) as client:
        response = client.get('/ui/setup')
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        report = response.json()
        assert report['scope'] == 'configuration_presence_only' and len(report['components']) == 4
        assert client.get('/ui/config').json()['asr_available'] == report['components'][1]['available']
        assert str(tmp_path) not in response.text
        assert client.get('/assets/setup.js').status_code == 200


def test_doctor_requires_only_chosen_features(monkeypatch, capsys):
    monkeypatch.setattr(setup_checks, 'package_present', lambda _: False)
    monkeypatch.setattr('lecture_copilot.config.Settings', lambda: Settings(_env_file=None,
        asr_model_path=None, translation_model_path=None, summary_endpoint=None, summary_model_name=None))
    assert main(['--json']) == 0
    assert json.loads(capsys.readouterr().out)['inference_tested'] is False
    assert main(['--json', '--require', 'asr', '--require', 'translation']) == 1
    capsys.readouterr()
    assert main([]) == 0
    assert '需要设置' in capsys.readouterr().out


def test_doctor_subprocess_never_imports_optional_engines():
    code = "from lecture_copilot.doctor import main; main(['--json']); import sys; assert not any(n in sys.modules for n in ['faster_whisper', 'ctranslate2', 'sentencepiece', 'docling', 'torch', 'numpy'])"
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['server_contacted'] is False


def test_invalid_settings_cli_is_redacted():
    env = {**os.environ, 'LECTURE_COPILOT_SUMMARY_TIMEOUT_SECONDS': 'private-secret-not-a-number'}
    result = subprocess.run([sys.executable, '-m', 'lecture_copilot.doctor', '--json'],
                            env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 2 and json.loads(result.stdout)['error'] == 'invalid_settings'
    assert 'private-secret-not-a-number' not in result.stdout + result.stderr

import os
import subprocess
import sys

import pytest

from lecture_copilot.config import Settings
from lecture_copilot.launcher import database_paths
from lecture_copilot.launcher import main as launch
from lecture_copilot.profile import MAX_PROFILE_BYTES, apply, load, main, save


def test_explicit_profile_paths_override_env_and_are_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.setenv('LECTURE_COPILOT_ASR_MODEL_PATH', 'environment-model')
    folder = tmp_path / 'config 目录'; folder.mkdir()
    path = save(folder / 'local.json', {'asr_model_path': '../models/asr', 'translation_model_path': '../models/zh',
                                      'data_dir': '../private 数据'})
    cwd = tmp_path / 'another'; cwd.mkdir(); monkeypatch.chdir(cwd)
    effective, directory = apply(Settings(_env_file=None), path)
    assert effective.asr_model_path == tmp_path / 'models/asr'
    assert effective.translation_model_path == tmp_path / 'models/zh'
    assert directory == tmp_path / 'private 数据'
    assert os.environ['LECTURE_COPILOT_ASR_MODEL_PATH'] == 'environment-model'
    assert not directory.exists()


def test_omitted_values_preserve_settings_and_null_can_disable_model_features(tmp_path):
    config = Settings(_env_file=None, asr_model_path=tmp_path / 'asr',
        summary_endpoint='http://127.0.0.1:8080/v1/chat/completions', summary_model_name='local')
    path = save(tmp_path / 'local.json', {'asr_model_path': None, 'summary_endpoint': None, 'summary_model_name': None})
    effective, directory = apply(config, path)
    assert effective.asr_model_path is None and effective.summary_endpoint is None
    assert effective.summary_model_name is None and directory is None
    assert config.asr_model_path == tmp_path / 'asr' and config.summary_model_name == 'local'
    assert database_paths(effective) == database_paths(config)


def test_copy_preserves_default_and_explicit_database_selection(tmp_path):
    path = save(tmp_path / 'local.json', {'translation_model_path': None})
    for config in (Settings(_env_file=None), Settings(_env_file=None, course_database_path=tmp_path / 'existing.sqlite3')):
        effective, _ = apply(config, path)
        assert database_paths(effective) == database_paths(config)
        assert ('course_database_path' in effective.model_fields_set) == ('course_database_path' in config.model_fields_set)


@pytest.mark.parametrize('values', [
    {}, {'schema_version': '2', 'data_dir': 'data'}, {'data_dir': None}, {'asr_model_path': True},
    {'asr_model_path': ''}, {'asr_model_path': 'bad\x00private'}, {'api_key': 'private'},
    {'summary_endpoint': 'http://127.0.0.1/v1/chat/completions'},
    {'summary_model_name': 'local'},
    {'summary_endpoint': 'https://remote.example/v1/chat/completions', 'summary_model_name': 'local'},
    {'summary_endpoint': 'http://user:secret@127.0.0.1/v1/chat/completions', 'summary_model_name': 'local'},
    {'summary_endpoint': 'http://127.0.0.1/v1/chat/completions?key=secret', 'summary_model_name': 'local'},
])
def test_invalid_cloud_credentials_or_unknown_configuration_never_writes(tmp_path, values):
    with pytest.raises(ValueError): save(tmp_path / 'new.json', values)
    assert not (tmp_path / 'new.json').exists()


@pytest.mark.parametrize('endpoint', ['http://localhost:8080/v1/chat/completions',
                                     'http://127.0.0.1:8080/v1/chat/completions',
                                     'http://[::1]:8080/v1/chat/completions'])
def test_local_summary_reuses_existing_endpoint_contract(tmp_path, endpoint):
    path = save(tmp_path / 'local.json', {'summary_endpoint': endpoint, 'summary_model_name': 'local'})
    effective, _ = apply(Settings(_env_file=None), path)
    assert effective.summary_endpoint == endpoint and effective.summary_model_name == 'local'


@pytest.mark.parametrize('payload', ['{"data_dir":"one","data_dir":"two"}', '{broken',
                                   '[]', '\ufeff{"data_dir":"data"}', 'x' * (MAX_PROFILE_BYTES + 1)])
def test_malformed_duplicate_or_oversized_profiles_fail_before_storage(tmp_path, payload, capsys):
    path = tmp_path / 'invalid.json'; path.write_text(payload, encoding='utf-8')
    assert launch(['--profile', str(path), '--check-only']) == 2
    assert '未输出配置内容' in capsys.readouterr().out
    assert set(tmp_path.iterdir()) == {path}


def test_existing_file_and_broken_link_are_not_overwritten(tmp_path):
    path = save(tmp_path / 'local.json', {'data_dir': 'data'})
    before = path.read_bytes()
    with pytest.raises(FileExistsError): save(path, {'data_dir': 'other'})
    assert path.read_bytes() == before
    link = tmp_path / 'link.json'
    try: link.symlink_to(tmp_path / 'missing')
    except OSError: return  # Windows may disallow symlinks without developer mode.
    with pytest.raises(FileExistsError): save(link, {'data_dir': 'other'})
    assert link.is_symlink() and not (tmp_path / 'missing').exists()


def test_failed_profile_write_removes_only_new_file(tmp_path, monkeypatch):
    previous = tmp_path / 'previous.json'; previous.write_bytes(b'untouched')
    monkeypatch.setattr(os, 'fsync', lambda _: (_ for _ in ()).throw(OSError('private-path')))
    with pytest.raises(OSError): save(tmp_path / 'failed.json', {'data_dir': 'data'})
    assert set(tmp_path.iterdir()) == {previous} and previous.read_bytes() == b'untouched'


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='named pipe check requires POSIX')
def test_named_pipe_profile_is_rejected_without_waiting_for_a_writer(tmp_path):
    pipe = tmp_path / 'not-a-json-file'; os.mkfifo(pipe)
    with pytest.raises(ValueError): load(pipe)


def test_utf8_output_budget_is_checked_before_creating_directory(tmp_path):
    with pytest.raises(ValueError):
        save(tmp_path / 'not-created/local.json', {name: '中' * 2000
             for name in ('asr_model_path', 'translation_model_path', 'data_dir')})
    assert not (tmp_path / 'not-created').exists()


def test_launch_check_only_profile_and_explicit_data_directory_precedence(tmp_path, capsys):
    path = save(tmp_path / 'local.json', {'data_dir': 'profile-data', 'asr_model_path': None})
    assert launch(['--profile', str(path), '--check-only', '--data-dir', str(tmp_path / 'chosen')]) == 0
    output = capsys.readouterr().out
    assert str(tmp_path / 'chosen/courses.sqlite3') in output
    assert not (tmp_path / 'chosen').exists() and not (tmp_path / 'profile-data').exists()
    assert launch(['--profile', str(path), '--check-only', '--require', 'asr']) == 1
    capsys.readouterr()


def test_creator_cli_saves_absolute_paths_without_mutating_environment_files(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / '.env').write_text('fixture untouched')
    assert main(['--output', 'local.json', '--asr-model', 'models/asr', '--data-dir', 'data']) == 0
    profile = load(tmp_path / 'local.json')
    assert profile['asr_model_path'] == tmp_path / 'models/asr'
    assert profile['data_dir'] == tmp_path / 'data'
    assert not (tmp_path / 'data').exists() and (tmp_path / '.env').read_text() == 'fixture untouched'
    capsys.readouterr()
    assert main(['--output', 'local.json', '--data-dir', 'another']) == 1
    capsys.readouterr()
    assert main(['--output', 'bad.json', '--summary-endpoint', 'http://private-secret.example/v1/chat/completions', '--summary-model', 'local']) == 2
    assert 'private-secret' not in capsys.readouterr().out
    assert not (tmp_path / 'bad.json').exists()


def test_profile_cli_and_read_checks_do_not_import_native_engines(tmp_path):
    code = """import sys
from lecture_copilot.profile import main,load
assert main(['--output',sys.argv[1],'--data-dir',sys.argv[2]]) == 0
load(sys.argv[1])
assert not any(n in sys.modules for n in ['faster_whisper','ctranslate2','sentencepiece','torch','numpy','docling'])
"""
    result = subprocess.run([sys.executable, '-c', code, str(tmp_path / 'local.json'), str(tmp_path / 'data')],
                            capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / 'data').exists()

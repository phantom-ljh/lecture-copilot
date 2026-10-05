import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest

from lecture_copilot.config import Settings
from lecture_copilot.launcher import database_paths, main, prepare_storage, run_server


def clean_env():
    env = {name: value for name, value in os.environ.items() if not name.startswith('LECTURE_COPILOT_')}
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    return env


def command(*args, cwd, env=None):
    return subprocess.run([sys.executable, '-m', 'lecture_copilot', *map(str, args)],
                          cwd=cwd, env=env or clean_env(), capture_output=True, text=True, timeout=15, check=False)


def test_stable_default_and_explicit_configured_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    config = Settings(_env_file=None)
    assert database_paths(config)['course_database_path'] == tmp_path / 'LectureCopilot/courses.sqlite3'
    custom = Settings(_env_file=None, course_database_path=tmp_path / 'existing.sqlite3')
    paths = database_paths(custom)
    assert paths['course_database_path'] == tmp_path / 'existing.sqlite3'
    assert paths['session_database_path'] == tmp_path / 'LectureCopilot/sessions.sqlite3'
    assert database_paths(custom, tmp_path / 'chosen')['course_database_path'] == tmp_path / 'chosen/courses.sqlite3'


@pytest.mark.skipif(not hasattr(signal, 'SIGUSR1'), reason='POSIX signal used to simulate Windows break replay')
def test_console_break_replay_returns_interrupt_and_restores_original_handler(monkeypatch):
    monkeypatch.setattr(signal, 'SIGBREAK', signal.SIGUSR1, raising=False)
    previous = signal.getsignal(signal.SIGUSR1)
    listener = object()

    class Server:
        def run(self, *, sockets):
            assert sockets == [listener]
            signal.raise_signal(signal.SIGUSR1)

    assert run_server(Server(), listener) == 130
    assert signal.getsignal(signal.SIGUSR1) == previous


def test_server_startup_failure_does_not_look_like_success():
    class Server:
        started = False

        def run(self, *, sockets):
            pass

    assert run_server(Server(), object()) == 1


def test_check_only_does_not_create_storage_or_import_native_engines(tmp_path):
    data = tmp_path / 'not-created'
    code = """from lecture_copilot.launcher import main
import sys
assert main(['--check-only', '--data-dir', sys.argv[1]]) == 0
assert not any(name in sys.modules for name in ['faster_whisper','ctranslate2','sentencepiece','docling','torch','numpy','uvicorn','lecture_copilot.main'])
"""
    result = subprocess.run([sys.executable, '-c', code, str(data)], cwd=tmp_path,
                            env=clean_env(), capture_output=True, text=True, timeout=15, check=False)
    assert result.returncode == 0, result.stderr
    assert not data.exists()
    assert str(data / 'courses.sqlite3') in result.stdout
    assert '未加载模型' in result.stdout


def test_required_feature_failure_does_not_bind_or_create_storage(tmp_path):
    result = command('--require', 'summary', '--data-dir', tmp_path / 'unused', cwd=tmp_path)
    assert result.returncode == 1
    assert '需要设置' in result.stdout and not (tmp_path / 'unused').exists()


@pytest.mark.parametrize('port', ['0', '65536', '-2', '8000.5', 'secret-invalid'])
def test_invalid_port_rejected_before_settings_or_storage(port, tmp_path):
    result = command('--port', port, '--data-dir', tmp_path / 'unused', cwd=tmp_path)
    assert result.returncode == 2 and not (tmp_path / 'unused').exists()


def test_invalid_settings_redacted_before_storage(tmp_path):
    result = command('--data-dir', tmp_path / 'unused', cwd=tmp_path,
                     env={**clean_env(), 'LECTURE_COPILOT_ASR_TIMEOUT_SECONDS': 'private-secret'})
    assert result.returncode == 2 and '配置值无效' in result.stdout
    assert 'private-secret' not in result.stdout + result.stderr
    assert not (tmp_path / 'unused').exists()


def test_occupied_port_does_not_open_other_server_or_create_storage(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0)); listener.listen()
        result = command('--port', listener.getsockname()[1], '--data-dir', tmp_path / 'unused', cwd=tmp_path)
    assert result.returncode == 1 and '无法监听本机端口' in result.stdout
    assert not (tmp_path / 'unused').exists()


def test_existing_databases_are_not_overwritten_by_directory_probe(tmp_path):
    paths = database_paths(Settings(_env_file=None), tmp_path)
    for path in paths.values(): path.write_bytes(b'private-existing-database')
    prepare_storage(paths)
    assert all(path.read_bytes() == b'private-existing-database' for path in paths.values())
    assert set(tmp_path.iterdir()) == set(paths.values())


def test_invalid_storage_returns_without_server_start(tmp_path):
    (tmp_path / 'courses.sqlite3').mkdir()
    with socket.socket() as reserved:
        reserved.bind(('127.0.0.1', 0)); port = reserved.getsockname()[1]
    result = command('--port', port, '--data-dir', tmp_path, cwd=tmp_path)
    assert result.returncode == 2 and '数据目录不可写或数据库路径无效' in result.stdout
    assert '服务启动后打开' not in result.stdout


def test_unwritable_directory_error_is_redacted(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr('lecture_copilot.launcher.prepare_storage',
                        lambda _: (_ for _ in ()).throw(PermissionError('private-path-secret')))
    with socket.socket() as reserved:
        reserved.bind(('127.0.0.1', 0)); port = reserved.getsockname()[1]
    assert main(['--data-dir', str(tmp_path), '--port', str(port)]) == 2
    assert 'private-path-secret' not in capsys.readouterr().out


def request(port, path, body=None):
    req = Request(f'http://127.0.0.1:{port}{path}',
                  data=None if body is None else json.dumps(body).encode(),
                  headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=2) as response:
        return response.status, response.read()


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX SIGINT smoke; Windows paths are covered independently')
def test_real_server_reopens_courses_and_audio_from_another_working_directory(tmp_path):
    data = tmp_path / 'saved-data'
    directories = [tmp_path / 'first', tmp_path / 'second']
    for directory in directories: directory.mkdir()
    course_id, capture_id = str(uuid4()), str(uuid4())
    pack = {'course_id': course_id, 'course_name': 'Accounting', 'content_fingerprint': 'a' * 64,
            'sources': [], 'topics': [], 'glossary': [], 'acronyms': [], 'formulas': [],
            'asr_phrase_hints': [], 'warnings': []}
    from test_capture import wav
    audio = wav(1600)
    for index, directory in enumerate(directories):
        with socket.socket() as reserved:
            reserved.bind(('127.0.0.1', 0)); port = reserved.getsockname()[1]
        with (directory / 'launcher.log').open('w+') as log:
            process = subprocess.Popen([sys.executable, '-m', 'lecture_copilot', '--data-dir', str(data),
                '--port', str(port)], cwd=directory, env=clean_env(), stdout=log, stderr=log)
            try:
                for _ in range(100):
                    try:
                        assert request(port, '/api/v1/health')[0] == 200
                        break
                    except URLError:
                        if process.poll() is not None: pytest.fail('local launcher exited before health check')
                        time.sleep(0.05)
                else: pytest.fail('local launcher startup timeout')
                assert request(port, '/')[0] == 200
                if index == 0:
                    assert request(port, '/api/v1/courses', pack)[0] == 200
                    assert request(port, '/api/v1/captures', {'capture_id': capture_id, 'title': 'Local classroom'})[0] == 200
                    req = Request(f'http://127.0.0.1:{port}/api/v1/captures/{capture_id}/chunks/0',
                                  data=audio, method='PUT', headers={'Content-Type': 'audio/wav'})
                    with urlopen(req, timeout=2) as response: assert response.status == 200
                else:
                    assert json.loads(request(port, f'/api/v1/courses/{course_id}')[1])['original_pack']['course_name'] == 'Accounting'
                    assert json.loads(request(port, f'/api/v1/captures/{capture_id}')[1])['chunk_count'] == 1
                    assert request(port, f'/api/v1/captures/{capture_id}/chunks/0/audio')[1] == audio
            finally:
                process.send_signal(signal.SIGINT)
                try: process.wait(timeout=10)
                except subprocess.TimeoutExpired: process.kill(); process.wait(); pytest.fail('launcher did not stop')
            assert process.returncode == 130
        assert not (directory / 'storage').exists()
    assert (data / 'courses.sqlite3').is_file() and (data / 'sessions.sqlite3').is_file()

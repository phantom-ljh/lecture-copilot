import json
import socket
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib.request import Request

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from lecture_copilot.config import settings
from lecture_copilot.deployment_check import MAX_RESPONSE, NoRedirect, Transport, check, main
from lecture_copilot.main import app

TOKEN = 'a1' * 32
ORIGIN = 'https://classroom.example'


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'network_origin', ORIGIN)
    monkeypatch.setattr(settings, 'network_access_token', SecretStr(TOKEN))
    monkeypatch.setattr(settings, 'course_database_path', tmp_path / 'courses.sqlite3')
    monkeypatch.setattr(settings, 'session_database_path', tmp_path / 'sessions.sqlite3')
    monkeypatch.setattr('lecture_copilot.api.ui.asr_setup', lambda s: SimpleNamespace(available=True))
    monkeypatch.setattr('lecture_copilot.api.ui.translation_available', lambda p: True)


def test_real_application_probe_logs_out_and_never_invokes_models(configured):
    paths = []
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        def request(url, data=None, headers=None):
            paths.append(url)
            r = client.request('GET' if data is None else 'POST', url, content=data, headers=headers)
            return r.status_code, r.headers, r.content
        report = check(ORIGIN, TOKEN, request)
        assert report['passed'], report
        assert len(report['checks']) == 8
        assert client.get('/api/v1/health').status_code == 401
    assert not any('/captures' in p or '/translate' in p or '/transcribe' in p for p in paths)
    assert TOKEN not in json.dumps(report)
    assert not report['model_inference_verified']


def test_missing_models_are_not_reported_ready(configured, monkeypatch):
    monkeypatch.setattr('lecture_copilot.api.ui.translation_available', lambda p: False)
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        def request(url, data=None, headers=None):
            r = client.request('GET' if data is None else 'POST', url, content=data, headers=headers)
            return r.status_code, r.headers, r.content
        report = check(ORIGIN, TOKEN, request)
    assert not report['passed']
    assert [r['check'] for r in report['checks'] if not r['passed']] == ['asr_translation_configured']


@pytest.mark.parametrize('failure', ['public', 'redirect', 'exception'])
def test_bad_initial_access_never_sends_password(failure):
    calls = []
    def request(url, data=None, headers=None):
        calls.append((url, data))
        if failure == 'exception':
            raise RuntimeError(TOKEN)
        return (200 if failure == 'public' else 302), {'Location': 'https://other.example'}, b'private'
    report = check(ORIGIN, TOKEN, request)
    assert not report['passed']
    assert len(calls) == 1 and calls[0][1] is None
    assert TOKEN not in json.dumps(report)


def test_redirect_handler_never_follows_external_or_same_origin():
    handler = NoRedirect()
    for destination in [ORIGIN + '/', 'https://other.example/']:
        assert handler.redirect_request(Request(ORIGIN), None, 303, '', {}, destination) is None


def test_transport_rejects_oversized_body():
    class Response:
        code = 200
        def __init__(self): self.headers = {}
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, count): return b'x' * count
    t = Transport()
    t.opener = SimpleNamespace(open=lambda *a, **k: Response())
    with pytest.raises(ValueError):
        t(ORIGIN)
    assert MAX_RESPONSE == 512 * 1024


def test_cli_missing_config_does_not_expose_details(tmp_path, capsys):
    assert main(['--env-file', str(tmp_path / TOKEN)]) == 1
    assert TOKEN not in capsys.readouterr().out


def test_https_over_tcp_with_trusted_test_ca(configured, tmp_path, monkeypatch):
    import uvicorn
    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-keyout', str(key), '-out', str(cert), '-subj', '/CN=localhost',
                    '-addext', 'subjectAltName=DNS:localhost'], check=True, capture_output=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        origin = f'https://localhost:{listener.getsockname()[1]}'
        monkeypatch.setattr(settings, 'network_origin', origin)
        server = uvicorn.Server(uvicorn.Config(app, log_level='error', ssl_certfile=str(cert),
                                               ssl_keyfile=str(key)))
        thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            assert not check(origin, TOKEN, Transport())['passed']  # Untrusted certificate.
            report = check(origin, TOKEN, Transport(str(cert)))
            assert report['passed'], report
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def test_logout_failure_is_not_hidden_by_earlier_success(configured):
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        def request(url, data=None, headers=None):
            if url.endswith('/network/logout'):
                return 500, {}, b'private error'
            r = client.request('GET' if data is None else 'POST', url, content=data, headers=headers)
            return r.status_code, r.headers, r.content
        report = check(ORIGIN, TOKEN, request)
    assert not report['passed']
    assert [r['check'] for r in report['checks'] if not r['passed']] == ['logout', 'logged_out_api_blocked']

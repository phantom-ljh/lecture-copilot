import json
import os
import socket
import subprocess
import sys
import time

import httpx
from test_capture import wav


def test_production_preview_client_over_real_tcp_keeps_latest_audio(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    origin = f'http://127.0.0.1:{port}'
    audio = tmp_path/'synthetic.wav'
    audio.write_bytes(wav(144000))
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(['src', 'tests']),
           'LECTURE_COPILOT_SESSION_DATABASE_PATH': str(tmp_path/'sessions.sqlite3'),
           'LECTURE_COPILOT_COURSE_DATABASE_PATH': str(tmp_path/'courses.sqlite3'),
           'LECTURE_COPILOT_ENABLE_LIVE_PREVIEW': 'false'}
    env.pop('LECTURE_COPILOT_NETWORK_ORIGIN', None)
    env.pop('LECTURE_COPILOT_NETWORK_ACCESS_TOKEN', None)
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'preview_transport_server:app',
                               '--host', '127.0.0.1', '--port', str(port), '--log-level', 'error'],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 10
        with httpx.Client(trust_env=False, timeout=1) as client:
            while True:
                if server.poll() is not None:
                    raise RuntimeError('test server startup failed')
                try:
                    if client.get(origin+'/api/v1/health').status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError('test server startup timeout')
                time.sleep(0.05)
        result = subprocess.run(['node', 'tests/js/preview_transport.cjs', origin, str(audio)],
                                check=False, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stdout + result.stderr
        evidence = json.loads(result.stdout)
        print(result.stdout.strip())
        assert evidence['audit']['asr_calls'] == 4
        assert evidence['cancellation']['admission_released']
        assert [trial['completed_windows'] for trial in evidence['trials']] == [1, 2]
        assert not (tmp_path/'sessions.sqlite3').exists()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)

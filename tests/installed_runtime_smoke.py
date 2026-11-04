"""Exercise an installed wheel outside the checkout, with only standard-library tooling."""
import argparse
import hashlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import wave
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4


def environment():
    return {**{key: value for key, value in os.environ.items()
               if not key.startswith('LECTURE_COPILOT_') and key not in ('PYTHONPATH', 'PYTHONHOME')},
            'PYTHONUTF8': '1'}


def execute(command, cwd):
    result = subprocess.run(command, cwd=cwd, env=environment(), capture_output=True,
                            text=True, encoding='utf-8', check=False, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f'installed command failed with exit {result.returncode}')
    return result.stdout


def request(port, path, body=None, method=None, media_type='application/json'):
    data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
    with urlopen(Request(f'http://127.0.0.1:{port}{path}', data=data, method=method,
                         headers={'Content-Type': media_type}), timeout=3) as response:
        return response.read(), response.headers


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = {'/assets/classroom-worklet.js'}

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ('href', 'src') and value and value.startswith('/assets/'):
                self.paths.add(value)


def exercise(python, root, upgrade_wheel=None):
    scripts = python.parent
    suffix = '.exe' if sys.platform == 'win32' else ''
    commands = {name: scripts / (name + suffix) for name in
                ('lecture-copilot', 'lecture-copilot-doctor', 'lecture-copilot-models')}
    if not all(path.is_file() for path in commands.values()):
        raise RuntimeError('installed console commands missing')
    first, second, data = root / 'first 工作目录', root / 'second 工作目录', root / 'private data 数据'
    first.mkdir(); second.mkdir()
    # Fail if an editable/source import or another interpreter masks a broken wheel.
    code = """import importlib.util,json,sys
from pathlib import Path
import lecture_copilot
p=Path(lecture_copilot.__file__).resolve()
assert p.is_relative_to(Path(sys.prefix).resolve()), 'package is not installed in selected environment'
assert 'site-packages' in p.parts, 'editable/source package cannot pass installed acceptance'
from lecture_copilot.doctor import main
assert main(['--json']) == 0
assert not any(n in sys.modules for n in ['faster_whisper','ctranslate2','sentencepiece','docling','torch','numpy'])
"""
    json.loads(execute([str(python), '-c', code], first))
    doctor = json.loads(execute([str(commands['lecture-copilot-doctor']), '--json'], first))
    if doctor['inference_tested'] or doctor['server_contacted']:
        raise RuntimeError('doctor performed unexpected inference/contact')
    json.loads(execute([str(commands['lecture-copilot-models']), 'list', '--json'], first))
    execute([str(commands['lecture-copilot']), '--check-only', '--data-dir', str(data)], first)
    if data.exists(): raise RuntimeError('check-only created private storage')
    profile = root / 'local 配置.json'
    execute([str(python), '-m', 'lecture_copilot.profile', '--output', str(profile),
             '--data-dir', str(data)], first)
    execute([str(commands['lecture-copilot']), '--check-only', '--profile', str(profile)], second)
    execute([str(commands['lecture-copilot-doctor']), '--json', '--profile', str(profile)], second)
    probe_code = """import io,json,sys
from contextlib import redirect_stdout
from lecture_copilot.runtime_probe import main
output=io.StringIO()
with redirect_stdout(output):
    status=main(['--profile',sys.argv[1],'--feature','asr','--feature','translation','--feature','summary','--check-only'])
report=json.loads(output.getvalue())
assert status == 1 and report['check_only']
assert not report['quality_verified'] and not report['microphone_tested']
assert all(c['status']=='blocked' and not c['attempted'] for c in report['components'])
assert not any(n in sys.modules for n in ['faster_whisper','ctranslate2','sentencepiece','docling','torch','numpy'])
"""
    execute([str(python), '-c', probe_code, str(profile)], second)
    if data.exists(): raise RuntimeError('profile configuration/check created private storage')
    with io.BytesIO() as buffer:
        with wave.open(buffer, 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
            audio.writeframes(b'\x7b\x00' * 1600)
        pcm = buffer.getvalue()
    course_id, capture_id = str(uuid4()), str(uuid4())
    pack = {'course_id': course_id, 'course_name': 'Accounting & Physics',
            'content_fingerprint': 'a' * 64, 'sources': [], 'topics': [], 'glossary': [],
            'acronyms': [], 'formulas': [], 'asr_phrase_hints': [], 'warnings': []}
    outcomes = []
    for index, cwd in enumerate((first, second)):
        if index == 1 and upgrade_wheel is not None:
            # The previous server has stopped. Keep the original, snapshot the
            # entire data directory, upgrade offline, then restore to an empty path.
            backup = root / 'backup'
            shutil.copytree(data, backup)
            execute([str(python), '-m', 'pip', 'install', '--no-deps',
                     str(upgrade_wheel)], second)
            data.rename(root / 'original-kept')
            shutil.copytree(backup, data)
            for original in backup.rglob('*'):
                if original.is_file() and original.read_bytes() != (data / original.relative_to(backup)).read_bytes():
                    raise RuntimeError('restored backup bytes differ')
        with socket.socket() as reserved:
            reserved.bind(('127.0.0.1', 0)); port = reserved.getsockname()[1]
        log_path = cwd / 'runtime.log'
        with log_path.open('wb') as log:
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == 'win32' else 0
            process = subprocess.Popen([str(commands['lecture-copilot']), '--profile', str(profile),
                '--port', str(port)], cwd=cwd, env={**environment(), 'PYTHONUTF8': '1'},
                stdout=log, stderr=log, creationflags=flags)
            try:
                deadline = time.monotonic() + 30
                while True:
                    try:
                        health = json.loads(request(port, '/api/v1/health')[0])
                        if health['status'] != 'ok': raise RuntimeError('unexpected health response')
                        break
                    except URLError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError('installed server failed to start') from None
                        time.sleep(.1)
                page = request(port, '/')[0]
                if b'classroom-start' not in page: raise RuntimeError('packaged workspace missing')
                assets = Assets(); assets.feed(page.decode('utf-8'))
                if len(assets.paths) < 5: raise RuntimeError('packaged asset references missing')
                for path in sorted(assets.paths):
                    if not request(port, path)[0]: raise RuntimeError('packaged asset missing')
                if index == 0:
                    request(port, '/api/v1/courses', pack)
                    request(port, '/api/v1/captures', {'capture_id': capture_id, 'title': 'Runtime smoke'})
                    request(port, f'/api/v1/captures/{capture_id}/chunks/0', pcm,
                            method='PUT', media_type='audio/wav')
                else:
                    saved = json.loads(request(port, f'/api/v1/courses/{course_id}')[0])
                    if saved['original_pack'] != {**pack, 'schema_version': '1', 'builder_name': 'rule-based', 'builder_version': '0.1.0'}:
                        raise RuntimeError('course did not survive restart')
                    capture = json.loads(request(port, f'/api/v1/captures/{capture_id}')[0])
                    if capture['chunk_count'] != 1: raise RuntimeError('capture did not survive restart')
                    restored, headers = request(port, f'/api/v1/captures/{capture_id}/chunks/0/audio')
                    if restored != pcm or headers['Cache-Control'] != 'no-store':
                        raise RuntimeError('private original audio changed')
                    if capture['chunks'][0]['sha256'] != hashlib.sha256(restored).hexdigest():
                        raise RuntimeError('restored audio evidence mismatch')
            finally:
                if process.poll() is None:
                    interrupt = signal.CTRL_BREAK_EVENT if sys.platform == 'win32' else signal.SIGINT
                    process.send_signal(interrupt)
                try: process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait()
                    raise RuntimeError('installed server did not stop gracefully') from None
        # A Windows console launcher can exit before its Python child finishes
        # handling the same control event. Still require bounded application cleanup.
        deadline = time.monotonic() + 15
        while 'Application shutdown complete.' not in log_path.read_text(encoding='utf-8') and time.monotonic() < deadline:
            time.sleep(.1)
        cleanup_log = log_path.read_text(encoding='utf-8')
        if process.returncode != 130 or 'Application shutdown complete.' not in cleanup_log:
            raise RuntimeError(f'application cleanup did not complete (exit {process.returncode}): {cleanup_log[-4000:]}')
        try:
            request(port, '/api/v1/health')
        except URLError:
            pass
        else:
            raise RuntimeError('server still accepts connections after cleanup')
        if (cwd / 'storage').exists(): raise RuntimeError('data leaked into working directory')
        outcomes.append({'working_directory': index + 1, 'startup': True, 'shutdown': True})
    return {'kind': 'installed_core_runtime_smoke', 'platform': sys.platform,
            'runs': outcomes, 'console_commands': 3, 'original_audio_verified': True,
            'upgrade_and_backup_restore_tested': upgrade_wheel is not None,
            'native_inference_tested': False, 'microphone_tested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', type=Path, required=True, help='Python in the clean wheel-installed environment')
    parser.add_argument('--upgrade-wheel', type=Path, help='Install this wheel between stopped runs, then restore the full data backup')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='lecture-installed-') as folder:
        # Keep venv interpreter symlinks: resolving them would select the base
        # interpreter and console scripts instead of the installed environment.
        print(json.dumps(exercise(args.python.absolute(), Path(folder),
                                 args.upgrade_wheel.absolute() if args.upgrade_wheel else None)))


if __name__ == '__main__':
    main()

"""Prepare a private Linux server workspace; never install or publish implicitly."""
import argparse
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from lecture_copilot.config import Settings


def prepare(directory: Path, origin: str, *, preview_mode: str = 'disabled') -> Path:
    if preview_mode not in ('disabled', 'text', 'text-bounded'):
        raise ValueError('unsupported preview mode')
    directory = directory.expanduser().absolute()
    # These paths enter shell, nginx and systemd syntax. Keep one portable subset.
    if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(directory)) or '..' in directory.parts:
        raise ValueError('部署目录须为不含空格或特殊字符的绝对 Linux 路径。')
    token = secrets.token_hex(32)
    Settings(_env_file=None, network_origin=origin, network_access_token=token)
    parsed = urlsplit(origin)
    if not re.fullmatch(r'[A-Za-z0-9.-]+', parsed.hostname or '') or parsed.port not in (None, 443):
        raise ValueError('首版模板要求标准 443 端口和 DNS 域名。')
    if parsed.hostname.startswith('-') or '..' in parsed.hostname:
        raise ValueError('域名格式无效。')
    # Exclusive creation prevents overwriting credentials or existing course data.
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chmod(directory, 0o700)
    env = f'''# PRIVATE: do not share or commit this file. All token holders share this workspace.
LECTURE_COPILOT_NETWORK_ORIGIN={origin}
LECTURE_COPILOT_NETWORK_ACCESS_TOKEN={token}
LECTURE_COPILOT_ASR_MODEL_PATH={directory}/models/asr-small
LECTURE_COPILOT_TRANSLATION_MODEL_PATH={directory}/models/opus-mt-en-zh
LECTURE_COPILOT_COURSE_DATABASE_PATH={directory}/data/courses.sqlite3
LECTURE_COPILOT_SESSION_DATABASE_PATH={directory}/data/sessions.sqlite3
LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=false
'''
    if preview_mode != 'disabled':
        env = env.replace('LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=false',
                          'LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=true')
        env += f'''LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH={directory}/models/asr-small
LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE=true
LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST=false
LECTURE_COPILOT_ENABLE_PREVIEW_WORD_AGREEMENT=false
LECTURE_COPILOT_ENABLE_PREVIEW_TEMPERATURE_ZERO=false
LECTURE_COPILOT_ENABLE_FORMAL_TEXT_DECODE=false
LECTURE_COPILOT_PREVIEW_BEAM_SIZE=3
LECTURE_COPILOT_PREVIEW_CPU_THREADS=2
LECTURE_COPILOT_ENABLE_SHARED_ASR_LANE=false
LECTURE_COPILOT_ENABLE_PREVIEW_FORMAL_PRIORITY=true
'''
    if preview_mode == 'text-bounded':
        env += 'LECTURE_COPILOT_PREVIEW_FORMAL_WAIT_SECONDS=3\n'
    preview_note = ('Experimental provisional text preview is enabled. It can omit words; '
                    'check stable archived captions. Ten-minute testing is not one-hour acceptance.'
                    if preview_mode != 'disabled' else 'Experimental preview is disabled.')
    start = f'''#!/bin/sh
set -eu
cd '{directory}'
exec '{directory}/.venv/bin/lecture-copilot' --network --data-dir '{directory}/data' --require asr --require translation "$@"
'''
    proxy = f'''# Administrator must supply a valid certificate and private key before enabling.
server {{
    listen 443 ssl;
    server_name {parsed.hostname};
    ssl_certificate /etc/lecture-copilot/fullchain.pem;
    ssl_certificate_key /etc/lecture-copilot/privkey.pem;
    location / {{
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $http_host;
        proxy_set_header Origin $http_origin;
        proxy_buffering off;
        proxy_read_timeout 650s;
        client_max_body_size 100m;
        client_body_timeout 30s;
        add_header Strict-Transport-Security "max-age=31536000" always;
    }}
}}
'''
    instructions = f'''# Private classroom pilot workspace

This is a server configuration, not a deployed or validated public service.
All access-token holders share the same courses and recordings. Do not invite
unrelated customers into one workspace. Browser users install no models.

1. On this Linux inference server, install Python 3.12, FFmpeg, and nginx.
2. Create the environment: `python3.12 -m venv {directory}/.venv`.
3. Install the supplied wheel with server extras (replace WHEEL with its path):
   `{directory}/.venv/bin/pip install 'WHEEL[asr,translation,models,ingestion]'`
4. Install the pinned free models on this server:
   `{directory}/.venv/bin/lecture-copilot-models install asr --directory {directory}/models/asr-small`
   `{directory}/.venv/bin/lecture-copilot-models install translation --directory {directory}/models/opus-mt-en-zh`
5. Run `{directory}/start-server.sh --check-only`. This checks configuration only;
   it does not prove successful inference. Run without that flag to serve locally.
6. Point the domain at this server, provide its valid TLS certificate/key at the
   paths in nginx.conf, review and test nginx configuration, then enable the proxy.
   Only expose HTTPS. The application listens on loopback, never public HTTP.
7. Run `{directory}/.venv/bin/lecture-copilot-check-url --env-file {directory}/.env`.
   This verifies HTTPS access/configuration, not model inference or browser behavior.
8. Visit {origin}/ and log in using the token from the private .env file.
   Make a short recording, check the original and translation, stop, export,
   reload and reopen it before inviting pilot users. Keep the service running.

.env contains the password: do not send it with diagnostic reports. Rotating it
invalidates existing sessions after server restart. Back up the whole data directory
while the application is stopped. Restore only into an empty workspace using the
same release; do not overwrite a live database. Models can be downloaded again.

Summary is not enabled by this template. {preview_note} Professional
translation quality and one-hour endurance have not passed final acceptance.
Hosting, hardware and bandwidth must already be available to the operator;
this package does not provision or charge for them. See release acceptance plan.
'''
    for name, content, mode in [('.env', env, 0o600), ('start-server.sh', start, 0o700),
                                ('nginx.conf', proxy, 0o600), ('OPERATIONS.md', instructions, 0o600)]:
        fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
    return directory


def main(argv=None):
    parser = argparse.ArgumentParser(description='生成私人课堂首版服务端配置；不安装、不联网发布、不覆盖目录。')
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--origin', required=True, help='例如 https://classroom.example.com')
    parser.add_argument('--preview-mode', choices=('disabled', 'text', 'text-bounded'), default='disabled',
                        help='text：显式试用临时预览；正式归档识别保持原配置，尚未完成课堂验收。')
    args = parser.parse_args(argv)
    try:
        result = prepare(args.directory, args.origin, preview_mode=args.preview_mode)
    except (ValueError, OSError):
        print('无法创建部署配置：请检查 HTTPS 域名、目录格式及权限；目标目录必须不存在。')
        return 2
    print(f'配置已生成：{result}/OPERATIONS.md；访问口令仅保存在私有 .env 中。尚未部署。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

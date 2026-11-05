import re
import stat
import subprocess

import pytest

from lecture_copilot.config import Settings
from lecture_copilot.deployment import main, prepare
from lecture_copilot.free_models import MODELS


def test_private_bundle_is_valid_and_contains_no_public_backend(tmp_path):
    root = prepare(tmp_path / 'pilot', 'https://classroom.example.com')
    settings = Settings(_env_file=root / '.env')
    assert settings.network_origin == 'https://classroom.example.com'
    token = settings.network_access_token.get_secret_value()
    assert re.fullmatch('[0-9a-f]{64}', token)
    assert settings.session_database_path == root / 'data/sessions.sqlite3'
    assert not settings.enable_live_preview
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / '.env').stat().st_mode) == 0o600
    assert subprocess.run(['sh', '-n', root / 'start-server.sh'], check=False).returncode == 0
    for path in root.iterdir():
        if path.name != '.env':
            assert token not in path.read_text()
    assert '--host 0.0.0.0' not in (root / 'start-server.sh').read_text()
    assert '--require asr --require translation' in (root / 'start-server.sh').read_text()
    assert 'proxy_pass http://127.0.0.1:8000' in (root / 'nginx.conf').read_text()
    installs = re.findall('models install ([a-z-]+)', (root / 'OPERATIONS.md').read_text())
    assert set(installs) == {'asr', 'translation'}
    assert set(installs) <= {m.id for m in MODELS}


def test_existing_workspace_never_overwritten(tmp_path):
    root = prepare(tmp_path / 'pilot', 'https://classroom.example.com')
    original = (root / '.env').read_bytes()
    with pytest.raises(FileExistsError):
        prepare(root, 'https://other.example.com')
    assert (root / '.env').read_bytes() == original


def test_explicit_text_preview_preserves_formal_decoding(tmp_path):
    root = prepare(tmp_path / 'pilot', 'https://classroom.example.com', preview_mode='text')
    settings = Settings(_env_file=root / '.env')
    assert settings.enable_live_preview and settings.enable_preview_text_decode
    assert not settings.enable_preview_alignment_first
    assert not settings.enable_formal_text_decode
    assert not settings.enable_preview_temperature_zero
    assert settings.preview_cpu_threads == 2 and settings.enable_preview_formal_priority
    assert 'provisional' in (root / 'OPERATIONS.md').read_text()
    assert stat.S_IMODE((root / '.env').stat().st_mode) == 0o600


def test_invalid_preview_mode_creates_nothing(tmp_path):
    target = tmp_path / 'pilot'
    with pytest.raises(ValueError):
        prepare(target, 'https://classroom.example.com', preview_mode='unbounded')
    assert not target.exists()


def test_cli_explicit_text_preview(tmp_path):
    root = tmp_path / 'pilot'
    assert main(['--directory', str(root), '--origin', 'https://classroom.example.com',
                 '--preview-mode', 'text']) == 0
    assert Settings(_env_file=root / '.env').enable_preview_text_decode


@pytest.mark.parametrize('origin', ['http://classroom.example.com', 'https://x/y',
    'https://x;evil', 'https://x:8443', 'https://u:p@x', 'https://x\nfoo', 'https://x..y'])
def test_invalid_origin_creates_nothing(tmp_path, origin):
    root = tmp_path / 'pilot'
    with pytest.raises(ValueError):
        prepare(root, origin)
    assert not root.exists()


@pytest.mark.parametrize('suffix', ['bad path', 'bad;path', 'bad$path', '../escape'])
def test_template_injection_paths_rejected(tmp_path, suffix):
    with pytest.raises(ValueError):
        prepare(tmp_path / suffix, 'https://classroom.example.com')


def test_cli_redacts_secret_and_reports_not_deployed(tmp_path, capsys):
    root = tmp_path / 'pilot'
    assert main(['--directory', str(root), '--origin', 'https://classroom.example.com']) == 0
    output = capsys.readouterr().out
    assert '尚未部署' in output
    assert Settings(_env_file=root / '.env').network_access_token.get_secret_value() not in output
    assert main(['--directory', str(root), '--origin', 'https://classroom.example.com']) == 2


def test_bounded_text_preset_uses_independent_preview_worker(tmp_path):
    root = tmp_path / 'bounded'
    assert main(['--directory', str(root), '--origin', 'https://classroom.example.com',
                 '--preview-mode', 'text-bounded']) == 0
    settings = Settings(_env_file=root / '.env')
    assert settings.enable_live_preview and settings.enable_preview_text_decode
    assert settings.enable_preview_formal_priority and settings.preview_formal_wait_seconds == 3
    assert not settings.enable_shared_asr_lane and not settings.enable_formal_text_decode

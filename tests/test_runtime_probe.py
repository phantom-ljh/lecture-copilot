import io
import json
import os
import subprocess
import sys
import wave
from types import SimpleNamespace

import pytest

from lecture_copilot import runtime_probe as probe
from lecture_copilot import setup_checks
from lecture_copilot.config import Settings
from lecture_copilot.profile import save


def wav(frames=1600, rate=16000, channels=1, width=2):
    with io.BytesIO() as buffer:
        with wave.open(buffer, 'wb') as audio:
            audio.setnchannels(channels); audio.setsampwidth(width); audio.setframerate(rate)
            audio.writeframes(b'\0' * (frames * channels * width))
        return buffer.getvalue()


@pytest.fixture
def configured(tmp_path, monkeypatch):
    for name in set(setup_checks.ASR_MODEL_FILES + setup_checks.TRANSLATION_MODEL_FILES):
        (tmp_path / name).write_bytes(b'not-a-model')
    monkeypatch.setattr(setup_checks, 'package_present', lambda _: True)
    monkeypatch.setattr(setup_checks.shutil, 'which', lambda _: '/fixture/ffmpeg')
    config = Settings(_env_file=None, asr_model_path=tmp_path, translation_model_path=tmp_path,
        summary_endpoint='http://127.0.0.1:8080/v1/chat/completions', summary_model_name='private-route')
    monkeypatch.setattr('lecture_copilot.config.Settings', lambda: config)
    return config


def test_selected_presence_only_never_calls_services(configured, monkeypatch, capsys):
    monkeypatch.setattr(probe, 'call_service', lambda *a: pytest.fail('unexpected inference'))
    assert probe.main(['--feature', 'summary', '--feature', 'asr', '--feature', 'asr', '--check-only']) == 0
    report = json.loads(capsys.readouterr().out)
    assert [c['feature'] for c in report['components']] == ['summary', 'asr']
    assert all(c['status'] == 'checked' and not c['attempted'] for c in report['components'])
    assert not report['quality_verified'] and not report['microphone_tested']
    assert not report['live_pipeline_tested']
    assert 'private-route' not in json.dumps(report)


def test_profile_overrides_and_does_not_create_storage(tmp_path, monkeypatch, capsys):
    profile = tmp_path / 'profile.json'
    data = tmp_path / 'new-data'
    model = tmp_path / 'model'
    save(profile, {'asr_model_path': str(model), 'data_dir': str(data)})
    actual = Settings(_env_file=None)
    # Profile.apply needs the real Settings type; intercept the check instead.
    monkeypatch.setattr('lecture_copilot.config.Settings', lambda: actual)
    seen = []
    original = setup_checks.build_report
    monkeypatch.setattr(setup_checks, 'build_report', lambda c: (seen.append(c), original(c))[1])
    assert probe.main(['--profile', str(profile), '--feature', 'asr', '--check-only']) == 1
    assert seen[0].asr_model_path == model and not data.exists()
    assert json.loads(capsys.readouterr().out)['components'][0]['status'] == 'blocked'
    from lecture_copilot.doctor import main
    assert main(['--profile', str(profile), '--json', '--require', 'asr']) == 1
    assert not json.loads(capsys.readouterr().out)['inference_tested'] and not data.exists()


def test_failures_are_independent_and_private(configured, monkeypatch):
    from lecture_copilot.asr.audio import ASRTimeout
    calls = []
    def call(feature, config, audio):
        calls.append(feature)
        if feature == 'asr': raise ASRTimeout('private path')
        if feature == 'translation': raise RuntimeError('private text')
        return 1
    monkeypatch.setattr(probe, 'call_service', call)
    report = probe.run(configured, ['asr', 'translation', 'summary'], audio=wav(), audio_seconds=.1)
    assert calls == ['asr', 'translation', 'summary']
    assert [c['status'] for c in report['components']] == ['timeout', 'failed', 'completed']
    assert [c['call_completed'] for c in report['components']] == [False, False, True]
    assert all(c['attempted'] and c['service_seconds'] >= 0 for c in report['components'])
    assert 'private' not in json.dumps(report)


def test_missing_feature_is_not_invoked_and_exit_is_one(configured, monkeypatch, capsys):
    configured.translation_model_path = None
    monkeypatch.setattr(probe, 'call_service', lambda *a: pytest.fail('missing feature invoked'))
    assert probe.main(['--feature', 'translation']) == 1
    item = json.loads(capsys.readouterr().out)['components'][0]
    assert item['status'] == 'blocked' and not item['attempted']
    assert 'missing_model_path' in item['issues']


@pytest.mark.parametrize('content', [b'not-wav', wav(frames=0), wav(rate=8000),
    wav(channels=2), wav(width=1), wav(frames=480001), wav()[:-2], b'x' * (probe.MAX_AUDIO_BYTES + 1)])
def test_invalid_audio_is_bounded_and_rejected_before_inference(content, tmp_path, configured, monkeypatch, capsys):
    path = tmp_path / 'private.wav'; path.write_bytes(content)
    monkeypatch.setattr(probe, 'call_service', lambda *a: pytest.fail('invalid audio invoked'))
    assert probe.main(['--feature', 'asr', '--audio', str(path)]) == 2
    output = capsys.readouterr().out
    assert json.loads(output)['error'] == 'invalid_probe_input'
    assert str(path) not in output and 'private' not in output


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='POSIX pipe test')
def test_pipe_is_rejected_without_waiting(tmp_path):
    path = tmp_path / 'input'; os.mkfifo(path)
    with pytest.raises(ValueError): probe.read_audio(path)


@pytest.mark.parametrize('args', [['--feature', 'asr'], ['--feature', 'translation', '--audio', 'private.wav'],
    ['--feature', 'summary', '--profile', 'private-missing.json']])
def test_invalid_cli_selection_is_redacted(args, capsys):
    assert probe.main(args) == 2
    assert 'private' not in capsys.readouterr().out


def test_asr_uses_exact_audio_and_disposes_service(tmp_path, configured, monkeypatch, capsys):
    from lecture_copilot.asr.service import IsolatedTranscriptionService
    path = tmp_path / 'private.wav'; content = wav(frames=480000); path.write_bytes(content)
    seen = []
    def transcribe(self, filename, audio, language):
        assert filename == 'probe.wav' and audio == content and language == 'en'
        assert self.model_path == configured.asr_model_path
        assert self.timeout_seconds == configured.asr_timeout_seconds
        return SimpleNamespace(segments=[])  # Silence is a completed call, not a quality pass.
    monkeypatch.setattr(IsolatedTranscriptionService, 'transcribe', transcribe)
    monkeypatch.setattr(IsolatedTranscriptionService, 'close', lambda s: seen.append('closed'))
    assert probe.main(['--feature', 'asr', '--audio', str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['audio_seconds'] == 30 and not report['quality_verified']
    assert report['components'][0]['output_units'] == 0 and seen == ['closed']
    assert str(path) not in json.dumps(report)


def test_translation_uses_synthetic_input_without_output_text(configured, monkeypatch, capsys):
    from lecture_copilot.translation.service import IsolatedTranslationService
    def translate(self, text):
        assert text == probe.TEXT and self.timeout_seconds == configured.translation_timeout_seconds
        return SimpleNamespace(translated_text='private generated text')
    monkeypatch.setattr(IsolatedTranslationService, 'translate', translate)
    assert probe.main(['--feature', 'translation']) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['components'][0]['input_kind'] == 'builtin_synthetic'
    assert report['components'][0]['output_units'] == len('private generated text')
    assert 'private' not in json.dumps(report)


def test_interrupt_returns_130(configured, monkeypatch, capsys):
    def interrupted(*args): raise KeyboardInterrupt
    monkeypatch.setattr(probe, 'call_service', interrupted)
    assert probe.main(['--feature', 'translation']) == 130
    assert json.loads(capsys.readouterr().out)['error'] == 'interrupted'


def test_check_only_subprocess_never_imports_native_engines():
    code = """import sys
from lecture_copilot.runtime_probe import main
assert main(['--feature', 'asr', '--feature', 'translation', '--feature', 'summary', '--check-only']) in (0,1)
assert not any(n in sys.modules for n in ['faster_whisper','ctranslate2','sentencepiece','docling','torch','numpy'])
"""
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['check_only']


def test_invalid_environment_does_not_leak():
    result = subprocess.run([sys.executable, '-m', 'lecture_copilot.runtime_probe', '--feature', 'summary'],
        env={**os.environ, 'LECTURE_COPILOT_SUMMARY_TIMEOUT_SECONDS': 'private-not-a-number'},
        capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 2 and 'private-not-a-number' not in result.stdout + result.stderr


def test_doctor_profile_error_is_redacted(capsys):
    from lecture_copilot.doctor import main
    assert main(['--profile', 'private-missing.json', '--json']) == 2
    assert 'private' not in capsys.readouterr().out


def test_repeated_translation_reuses_one_owned_service_and_redacts_outputs(configured, monkeypatch, capsys):
    services = []
    class Service:
        def __init__(self, path, timeout):
            self._process = object()
            self.calls = 0
            self.closed = False
            services.append(self)
        def translate(self, text):
            assert text == probe.TEXT
            self.calls += 1
            return SimpleNamespace(translated_text='private generated text')
        def close(self):
            self.closed = True
    monkeypatch.setattr('lecture_copilot.translation.warm_service.WarmTranslationService', Service)
    assert probe.main(['--feature', 'translation', '--translation-runs', '3']) == 0
    report = json.loads(capsys.readouterr().out)
    samples = report['components'][0]['repeated_calls']
    assert [s['worker_reused'] for s in samples] == [False, True, True]
    assert all(s['status'] == 'completed' and s['service_seconds'] >= 0 for s in samples)
    assert services[0].calls == 3 and services[0].closed
    assert not report['quality_verified'] and not report['live_pipeline_tested']
    assert 'private' not in json.dumps(report)


@pytest.mark.parametrize('failure', ['timeout', 'failed', 'interrupt'])
def test_repeated_failure_stops_without_retry_and_always_closes(configured, monkeypatch, failure):
    from lecture_copilot.translation.models import TranslationTimeout
    calls = []
    class Service:
        def __init__(self, path, timeout):
            pass
        def translate(self, text):
            calls.append('call')
            if failure == 'interrupt':
                raise KeyboardInterrupt
            if failure == 'timeout':
                raise TranslationTimeout('private')
            raise RuntimeError('private')
        def close(self):
            calls.append('close')
    monkeypatch.setattr('lecture_copilot.translation.warm_service.WarmTranslationService', Service)
    if failure == 'interrupt':
        with pytest.raises(KeyboardInterrupt):
            probe.repeated_translation(configured, 3)
    else:
        report = probe.run(configured, ['translation'], translation_runs=3)
        item = report['components'][0]
        assert item['status'] == ('timeout' if failure == 'timeout' else 'failed')
        assert not item['call_completed'] and len(item['repeated_calls']) == 1
        assert item['service_seconds'] >= 0 and 'private' not in json.dumps(report)
    assert calls == ['call', 'close']


@pytest.mark.parametrize('args', [
    ['--feature', 'translation', '--translation-runs', '0'],
    ['--feature', 'translation', '--translation-runs', '6'],
    ['--feature', 'asr', '--translation-runs', '3'],
    ['--feature', 'summary', '--translation-runs', '2'],
    ['--feature', 'translation', '--feature', 'summary', '--translation-runs', '3'],
])
def test_repeat_budget_and_selection_are_checked_before_inference(args, configured, monkeypatch, capsys):
    monkeypatch.setattr(probe, 'repeated_translation', lambda *a: pytest.fail('invalid call'))
    assert probe.main(args) == 2
    assert json.loads(capsys.readouterr().out)['error'] == 'invalid_probe_input'


def test_repeated_check_only_does_not_create_service(configured, monkeypatch, capsys):
    monkeypatch.setattr(probe, 'repeated_translation', lambda *a: pytest.fail('presence must stay lazy'))
    assert probe.main(['--feature', 'translation', '--translation-runs', '3', '--check-only']) == 0
    assert not json.loads(capsys.readouterr().out)['components'][0]['attempted']

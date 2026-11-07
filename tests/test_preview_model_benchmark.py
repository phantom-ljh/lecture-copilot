from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.benchmark_preview_models import run


class Provider:
    def __init__(self, name, calls):
        self.model_sha256 = name * 64
        self.calls = calls
        self.name = name
        self.temperature_zero = False

    def warmup(self):
        self.calls.append((self.name, 'warmup'))

    def transcribe(self, path, source, duration, language, **options):
        assert Path(path).read_bytes()
        assert language == 'en' and source.filename == 'preview.wav'
        self.calls.append((self.name, duration, options))
        return SimpleNamespace(raw_text='PRIVATE SPEECH', inference_seconds=1,
                               decode_timing=SimpleNamespace(model_dump=dict))


def test_paired_windows_cover_tail_once_and_exclude_warmup_from_scores(capsys):
    calls = []
    models = {name: Provider(name[0], calls) for name in ('baseline', 'candidate')}
    report = run(b'\0\0' * 20 * 16000, models, ['private', 'speech'] * 3)
    assert report['status'] == 'completed'
    assert [x['model'] for x in report['items']] == [
        'baseline', 'candidate', 'candidate', 'baseline', 'baseline', 'candidate']
    for name in models:
        items = [x for x in report['items'] if x['model'] == name]
        assert [x['sample_count'] for x in items] == [144000, 144000, 32000]
        assert [x['start_sample'] for x in items] == [0, 144000, 288000]
        assert report['models'][name]['native_total_seconds'] == 3
        assert report['models'][name]['publisher_caption_global_wer']['deletions'] == 0
    assert calls[6][2] == {'preview_start_sample': 144000}
    assert calls[-1][2] == {'preview_start_sample': None}
    import json
    assert 'PRIVATE SPEECH' not in json.dumps(report) + capsys.readouterr().out


@pytest.mark.parametrize('pcm', [b'', b'\0', b'\0\0' * 15999])
def test_invalid_audio_is_rejected_before_model_work(pcm):
    with pytest.raises(ValueError):
        run(pcm, {}, ['word'])


def test_model_failure_cannot_be_reported_as_completed():
    class Broken(Provider):
        def transcribe(self, *args, **kwargs):
            raise TimeoutError('failed decode')
    with pytest.raises(TimeoutError):
        run(b'\0\0' * 16000, {'baseline': Broken('b', []), 'candidate': Provider('c', [])}, ['a'])


@pytest.mark.parametrize('baseline_zero,candidate_zero,reverse', [
    (True, True, False), (True, True, True), (True, False, False), (False, True, True),
])
def test_cli_preserves_explicit_policy_and_reversed_role_labels(
        tmp_path, monkeypatch, baseline_zero, candidate_zero, reverse):
    import sys

    import tools.benchmark_preview_models as tool
    from lecture_copilot.classroom_benchmark import wav_chunk
    audio = tmp_path / 'audio.wav'
    audio.write_bytes(wav_chunk(b'\0\0' * 60 * 16000))
    calls, observed = [], []

    def provider(path, **options):
        calls.append((path.name, options))
        return SimpleNamespace(model_sha256=path.name[0] * 64)

    def evaluate(pcm, models, words):
        observed.append(list(models))
        return {'models': {}, 'status': 'completed'}

    monkeypatch.setattr(tool, 'FasterWhisperProvider', provider)
    monkeypatch.setattr(tool, 'load', lambda *args: SimpleNamespace(references=[['word']], source={}))
    monkeypatch.setattr(tool, 'run', evaluate)
    argv = ['tool', '--audio', str(audio), '--captions', 'unused', '--caption-source', 'unused',
            '--baseline', str(tmp_path / 'baseline'), '--candidate', str(tmp_path / 'candidate'),
            '--output', str(tmp_path / 'out.json')]
    for selected, flag in [(baseline_zero, '--baseline-temperature-zero'),
                           (candidate_zero, '--candidate-temperature-zero'),
                           (reverse, '--candidate-first')]:
        if selected:
            argv.append(flag)
    monkeypatch.setattr(sys, 'argv', argv)
    tool.main()
    assert observed == [['candidate', 'baseline'] if reverse else ['baseline', 'candidate']]
    assert {name: options['temperature_zero'] for name, options in calls} == {
        'baseline': baseline_zero, 'candidate': candidate_zero}

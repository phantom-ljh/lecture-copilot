import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from lecture_copilot.classroom_benchmark import wav_chunk


def module():
    spec = importlib.util.spec_from_file_location('short_cadence', Path('tools/benchmark_short_cadence.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def inputs(tmp_path, monkeypatch, *, mismatch=False, seconds=120):
    source=json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture2.json').read_text())
    captions=b'WEBVTT\n\n00:00:00.000 --> 00:02:00.000\nhello\n'
    source['captions_sha256']=('f'*64 if mismatch else hashlib.sha256(captions).hexdigest())
    (tmp_path/'source.json').write_text(json.dumps(source))
    (tmp_path/'captions.vtt').write_bytes(captions)
    (tmp_path/'audio.wav').write_bytes(wav_chunk(b'\0\0'*(seconds*16000)))
    monkeypatch.setattr(sys,'argv',['tool','--audio',str(tmp_path/'audio.wav'),'--captions',str(tmp_path/'captions.vtt'),
        '--caption-source',str(tmp_path/'source.json'),'--asr-model','unused','--translation-model','unused',
        '--output',str(tmp_path/'result.json')])


@pytest.mark.parametrize('mismatch,seconds',[(True,120),(False,119)])
def test_bad_reference_or_short_audio_never_initializes_model_or_creates_report(tmp_path,monkeypatch,mismatch,seconds):
    value=module();inputs(tmp_path,monkeypatch,mismatch=mismatch,seconds=seconds)
    monkeypatch.setattr(value,'WarmTranscriptionService',lambda *args:pytest.fail('unexpected native model'))
    with pytest.raises(ValueError):value.main()
    assert not (tmp_path/'result.json').exists()


def test_existing_report_never_overwritten(tmp_path,monkeypatch):
    value=module();inputs(tmp_path,monkeypatch)
    output=tmp_path/'result.json';output.write_text('KEEP')
    monkeypatch.setattr(value,'WarmTranscriptionService',lambda *args:pytest.fail('unexpected native model'))
    with pytest.raises(ValueError):value.main()
    assert output.read_text()=='KEEP'


@pytest.mark.parametrize('cadences', [['15', '15'], ['5', '15', '5']])
def test_duplicate_cadences_rejected_before_native_model(tmp_path, monkeypatch, cadences):
    value = module()
    inputs(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, 'argv', sys.argv + ['--cadences', *cadences])
    monkeypatch.setattr(value, 'WarmTranscriptionService', lambda *args: pytest.fail('unexpected native model'))
    with pytest.raises(ValueError):
        value.main()

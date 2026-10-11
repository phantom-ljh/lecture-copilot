import importlib.util
import sys

import pytest
from test_capture import wav


def module():
    spec = importlib.util.spec_from_file_location('preview_bench', 'tools/benchmark_preview_stream.py')
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


@pytest.mark.parametrize('case', ['existing', 'short', 'source'])
def test_probe_invalid_input_never_starts_server_or_overwrites_report(tmp_path, monkeypatch, case):
    value = module()
    output = tmp_path / 'result.json'
    if case == 'existing':
        output.write_text('KEEP')
    audio = tmp_path / 'input.wav'
    audio.write_bytes(wav(11 * 16000))
    monkeypatch.setattr(sys, 'argv', ['tool', '--audio', str(audio), '--output', str(output),
                                     '--asr-model', 'unused', '--translation-model', 'unused',
                                     '--source-id', 'bad id' if case == 'source' else 'example'])
    monkeypatch.setattr(value.subprocess, 'Popen', lambda *a, **k: pytest.fail('server started'))
    with pytest.raises(ValueError):
        value.main()
    assert output.read_text() == 'KEEP' if case == 'existing' else not output.exists()

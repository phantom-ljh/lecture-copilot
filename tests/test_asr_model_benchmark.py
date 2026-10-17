import importlib.util
import sys
from pathlib import Path

import pytest


def test_identical_weights_never_start_model_comparison(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('model_probe', 'tools/benchmark_asr_models.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    baseline, candidate = tmp_path/'baseline', tmp_path/'candidate'
    for directory in (baseline, candidate):
        directory.mkdir()
        (directory/'model.bin').write_bytes(b'same weights')
    output = tmp_path/'report.json'
    monkeypatch.setattr(sys, 'argv', ['tool', '--audio', 'unused', '--captions', 'unused',
        '--caption-source', 'unused', '--baseline', str(baseline), '--candidate', str(candidate),
        '--output', str(output)])
    monkeypatch.setattr(module, 'WarmTranscriptionService', lambda *a: pytest.fail('worker started'))
    with pytest.raises(ValueError, match='distinct model weights'):
        module.main()
    assert not output.exists()

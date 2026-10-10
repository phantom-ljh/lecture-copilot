import builtins
import os
import sys
from types import SimpleNamespace

from lecture_copilot.asr.provider import FasterWhisperProvider


def test_telemetry_opt_out_precedes_native_import_and_model_load(tmp_path, monkeypatch):
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'test')
    events = []
    original = builtins.__import__

    class Model:
        def __init__(self, *args, **kwargs):
            assert events == ['import', 'disable-api']
            assert os.environ['ORT_DISABLE_TELEMETRY'] == '1'
            events.append('model')

    def importer(name, *args, **kwargs):
        if name == 'faster_whisper':
            assert os.environ['ORT_DISABLE_TELEMETRY'] == '1'
            events.append('import')
            return SimpleNamespace(WhisperModel=Model)
        return original(name, *args, **kwargs)

    monkeypatch.setenv('ORT_DISABLE_TELEMETRY', '0')
    monkeypatch.setitem(sys.modules, 'onnxruntime', SimpleNamespace(
        disable_telemetry_events=lambda: events.append('disable-api')))
    monkeypatch.setattr(builtins, '__import__', importer)
    FasterWhisperProvider(tmp_path)
    assert events == ['import', 'disable-api', 'model']

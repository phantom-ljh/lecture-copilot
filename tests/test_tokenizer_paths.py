import hashlib
import sys
from types import SimpleNamespace

import pytest

from lecture_copilot.translation import provider
from lecture_copilot.translation.models import TranslationUnavailable


def test_provider_loads_exact_tokenizer_bytes_from_unicode_path(tmp_path, monkeypatch):
    directory = tmp_path / '模型 陆俊昊'
    directory.mkdir()
    for name in provider.MODEL_FILES:
        (directory / name).write_bytes(b'fixture')
    source, target = b'\x00source-proto\xff', b'\x00target-proto\xfe'
    (directory / 'source.spm').write_bytes(source)
    (directory / 'target.spm').write_bytes(target)
    calls = []
    def processor(**kwargs):
        assert set(kwargs) == {'model_proto'}
        calls.append(kwargs['model_proto'])
        return object()
    def translator(path, **kwargs):
        assert path == str(directory)
        assert kwargs == {'device': 'cpu', 'compute_type': 'int8', 'inter_threads': 1, 'intra_threads': 2}
        return object()
    monkeypatch.setitem(sys.modules, 'sentencepiece', SimpleNamespace(SentencePieceProcessor=processor))
    monkeypatch.setitem(sys.modules, 'ctranslate2', SimpleNamespace(__version__='fixture', Translator=translator))
    selected = provider.MarianTranslationProvider(directory)
    assert calls == [source, target]
    assert selected.tokenizer_sha256 == hashlib.sha256(source + target).hexdigest()
    assert selected.model_sha256 == hashlib.sha256(b'fixture').hexdigest()


@pytest.mark.parametrize('size', [0, provider.MAX_TOKENIZER_BYTES + 1])
def test_tokenizer_read_is_bounded(size, tmp_path):
    path = tmp_path / 'source.spm'
    with path.open('wb') as stream:
        if size: stream.truncate(size)
    with pytest.raises(TranslationUnavailable): provider.read_tokenizer(path)


def test_tokenizer_budget_boundary_and_missing_file(tmp_path):
    path = tmp_path / 'target.spm'
    with path.open('wb') as stream: stream.truncate(provider.MAX_TOKENIZER_BYTES)
    assert len(provider.read_tokenizer(path)) == provider.MAX_TOKENIZER_BYTES
    with pytest.raises(FileNotFoundError): provider.read_tokenizer(tmp_path / 'missing.spm')

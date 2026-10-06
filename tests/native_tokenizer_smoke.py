"""Real SentencePiece loading from Unicode paths; no translation weights or inference."""
import hashlib
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import sentencepiece

from lecture_copilot.translation.provider import MODEL_FILES, MarianTranslationProvider


def main():
    serialized = io.BytesIO()
    sentencepiece.SentencePieceTrainer.train(sentence_iterator=iter([
        'Revenue increased from one hundred to one hundred and twenty dollars.',
        'No increase in costs was reported.', 'Physics and accounting are different subjects.',
    ]), model_writer=serialized, vocab_size=64, hard_vocab_limit=False, minloglevel=2)
    data = serialized.getvalue()
    # Isolate the SentencePiece defect; native CTranslate2 is not exercised here.
    sys.modules['ctranslate2'] = SimpleNamespace(__version__='fixture', Translator=lambda *a, **k: object())
    with TemporaryDirectory(prefix='lecture-tokenizer-') as temporary:
        directory = Path(temporary) / '模型 陆俊昊 with spaces'
        directory.mkdir()
        for name in MODEL_FILES: (directory / name).write_bytes(b'fixture')
        for name in ('source.spm', 'target.spm'): (directory / name).write_bytes(data)
        selected = MarianTranslationProvider(directory)
        expected = sentencepiece.SentencePieceProcessor(model_proto=data)
        text = 'Revenue increased from 100 to 120 dollars.'
        assert selected.source.encode(text) == expected.encode(text)
        assert selected.target.decode(selected.target.encode(text)) == expected.decode(expected.encode(text))
        assert selected.tokenizer_sha256 == hashlib.sha256(data + data).hexdigest()
    print(json.dumps({'check': 'native_sentencepiece_unicode_path', 'platform': sys.platform,
                      'passed': True, 'synthetic_tokenizer': True, 'native_translation_tested': False}))


if __name__ == '__main__': main()

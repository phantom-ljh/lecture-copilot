"""Offline MADLAD candidate; not registered as a production backend."""
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Literal

from lecture_copilot.translation.models import TranslationResult, TranslationUnavailable
from lecture_copilot.translation.provider import (
    DecodeLimitReached,
    MarianTranslationProvider,
    read_tokenizer,
)
from lecture_copilot.translation.warm_service import WarmTranslationService
from lecture_copilot.translation.warm_worker import serve_worker

MODEL_FILES = ('model.bin', 'config.json', 'shared_vocabulary.json', 'spiece.model')


class MadladCandidateResult(TranslationResult):
    engine: Literal['ctranslate2-t5'] = 'ctranslate2-t5'
    model_name: Literal['madlad400-3b-candidate'] = 'madlad400-3b-candidate'
    target_language: Literal['zh'] = 'zh'


def candidate_available(path):
    return bool(path and all((path / f).is_file() for f in MODEL_FILES)
                and importlib.util.find_spec('ctranslate2')
                and importlib.util.find_spec('sentencepiece'))


def validate_config(path):
    if ((path / 'config.json').stat().st_size > 65536
            or (path / 'shared_vocabulary.json').stat().st_size > 16 * 1024 * 1024):
        raise TranslationUnavailable('candidate metadata exceeds budget')
    config = json.loads((path / 'config.json').read_bytes())
    vocab = json.loads((path / 'shared_vocabulary.json').read_bytes())
    if (not isinstance(config, dict) or not isinstance(vocab, list)
            or not all(t in vocab for t in ('<2zh>', '</s>', '<unk>'))
            or config.get('add_source_bos') is not False
            or config.get('add_source_eos') is not False
            or config.get('decoder_start_token') != '<unk>'
            or config.get('eos_token') != '</s>'):
        raise TranslationUnavailable('unsupported candidate token configuration')


class MadladCandidateProvider(MarianTranslationProvider):
    result_type = MadladCandidateResult

    def __init__(self, model_path: Path):
        if not candidate_available(model_path):
            raise TranslationUnavailable()
        validate_config(model_path)
        import ctranslate2
        import sentencepiece
        self.engine_version = ctranslate2.__version__
        data = read_tokenizer(model_path / 'spiece.model')
        self.source = self.target = sentencepiece.SentencePieceProcessor(model_proto=data)
        self.tokenizer_sha256 = hashlib.sha256(data).hexdigest()
        with (model_path / 'model.bin').open('rb') as stream:
            self.model_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
        self.translator = ctranslate2.Translator(
            str(model_path), device='cpu', compute_type='int8', inter_threads=1, intra_threads=2
        )

    def _decode(self, part):
        tokens = [*self.source.encode('<2zh> ' + part, out_type=str), '</s>']
        output = self.translator.translate_batch(
            [tokens], beam_size=2, max_input_length=0,
            max_decoding_length=256, return_end_token=True,
        )[0].hypotheses[0]
        if not output or output[-1] != '</s>':
            raise DecodeLimitReached()
        return self.target.decode(output[:-1]).strip()


def serve_candidate_worker(connection, path):
    serve_worker(connection, path, provider_factory=MadladCandidateProvider)


class MadladCandidateService(WarmTranslationService):
    result_type = MadladCandidateResult

    def __init__(self, model_path: Path | None, timeout_seconds=35):
        super().__init__(model_path, timeout_seconds, worker_target=serve_candidate_worker)

    def is_available(self):
        return candidate_available(self.model_path)

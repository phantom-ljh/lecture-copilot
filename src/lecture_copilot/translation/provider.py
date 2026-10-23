import hashlib
import re
import time
from itertools import pairwise
from pathlib import Path

from lecture_copilot.translation.models import (
    TranslationChunk,
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationUnavailable,
    text_hash,
)

MODEL_FILES = ("model.bin", "config.json", "shared_vocabulary.json", "source.spm", "target.spm")
MAX_TOKENIZER_BYTES = 8 * 1024 * 1024
MAX_RECOVERY_PARTS = 8


def recovery_parts(text: str) -> list[str]:
    """One bounded clause split, retaining punctuation and every whitespace character."""
    cuts = [match.end() for match in re.finditer(r"[.!?,;]\s+", text)]
    cuts = [cut for cut in cuts if text[cut:].strip()]
    if not cuts or len(cuts) >= MAX_RECOVERY_PARTS:
        raise TranslationFailed("translation cannot be recovered within clause budget")
    bounds = [0, *cuts, len(text)]
    return [text[left:right] for left, right in pairwise(bounds)]



def read_tokenizer(path: Path) -> bytes:
    # Python handles Unicode Windows paths; native SentencePiece file loading may not.
    with path.open('rb') as stream:
        data = stream.read(MAX_TOKENIZER_BYTES + 1)
    if not 0 < len(data) <= MAX_TOKENIZER_BYTES:
        raise TranslationUnavailable('tokenizer exceeds budget or is empty')
    return data


def split_source(text: str, encode) -> list[str]:
    """Preserve every source character; bound both characters and tokenized input."""
    chunks = []
    pending = [text]
    while pending:
        part = pending.pop()
        if len(part) <= 400 and len(encode(part)) <= 180:
            chunks.append(part)
            if len(chunks) > 64:
                raise TranslationFailed("source exceeds chunk budget")
            continue
        if len(part) < 2:
            raise TranslationFailed("source token exceeds budget")
        limit = min(400, max(1, len(part) // 2))
        boundaries = [m.end() for m in re.finditer(r"[.!?]\s+|\s+", part[:limit])]
        cut = boundaries[-1] if boundaries and boundaries[-1] >= limit // 2 else limit
        pending.extend((part[cut:], part[:cut]))
        if len(pending) + len(chunks) > 64:
            raise TranslationFailed("source exceeds chunk budget")
    return chunks


class MarianTranslationProvider:
    result_type = TranslationResult

    def __init__(self, model_path: Path):
        if not all((model_path / name).is_file() for name in MODEL_FILES):
            raise TranslationUnavailable()
        try:
            import ctranslate2
            import sentencepiece
        except ImportError as exc:
            raise TranslationUnavailable() from exc
        self.engine_version = ctranslate2.__version__
        source_bytes = read_tokenizer(model_path / 'source.spm')
        target_bytes = read_tokenizer(model_path / 'target.spm')
        self.source = sentencepiece.SentencePieceProcessor(
            model_proto=source_bytes
        )
        self.target = sentencepiece.SentencePieceProcessor(
            model_proto=target_bytes
        )
        self.translator = ctranslate2.Translator(
            str(model_path), device="cpu", compute_type="int8", inter_threads=1, intra_threads=2
        )
        with (model_path / "model.bin").open("rb") as stream:
            self.model_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        tokenizer_hash = hashlib.sha256()
        for data in (source_bytes, target_bytes):
            tokenizer_hash.update(data)
        self.tokenizer_sha256 = tokenizer_hash.hexdigest()

    def _decode(self, part: str) -> str:
        tokens = [">>cmn_Hans<<", *self.source.encode(part, out_type=str), "</s>"]
        output = self.translator.translate_batch(
            [tokens], beam_size=2, max_input_length=0,
            max_decoding_length=256, return_end_token=True,
        )[0].hypotheses[0]
        if not output or output[-1] != "</s>":
            raise DecodeLimitReached()
        return self.target.decode(output[:-1]).strip()

    def translate(self, text: str) -> TranslationResult:
        TranslationRequest(text=text)
        started = time.monotonic()
        parts = split_source(text, lambda part: self.source.encode(part, out_type=str))
        chunks = []
        for index, part in enumerate(parts):
            translated = ""
            if part.strip():
                try:
                    translated = self._decode(part)
                except DecodeLimitReached:
                    shorter = recovery_parts(part)
                    # Reserve space for every unattempted original part. Do not recurse,
                    # alter decoding accuracy settings, or accept partial native output.
                    if len(chunks) + len(shorter) + len(parts) - index - 1 > 64:
                        raise TranslationFailed("translation recovery exceeds chunk budget")
                    for subpart in shorter:
                        if len(self.source.encode(subpart, out_type=str)) > 180:
                            raise TranslationFailed("translation recovery exceeds token budget")
                        chunks.append(TranslationChunk(
                            source_text=subpart, translated_text=self._decode(subpart),
                            decode_recovery="punctuation_split_after_decode_limit",
                        ))
                    continue
            chunks.append(TranslationChunk(source_text=part, translated_text=translated))
        return self.result_type(
            source_text=text,
            source_sha256=text_hash(text),
            chunks=chunks,
            translated_text="\n".join(c.translated_text for c in chunks if c.translated_text),
            engine_version=self.engine_version,
            model_sha256=self.model_sha256,
            tokenizer_sha256=self.tokenizer_sha256,
            inference_seconds=time.monotonic() - started,
        )


class DecodeLimitReached(TranslationFailed):
    """Only a missing native end token is eligible for one clause-split recovery."""

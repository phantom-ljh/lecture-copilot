import hashlib
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.translation.quality import NumericReview, review_numbers

MAX_TEXT = 6000
MAX_RESULT_BYTES = 256 * 1024


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    source_language: Literal["en"] = "en"
    target_language: Literal["zh-Hans"] = "zh-Hans"

    @model_validator(mode="after")
    def meaningful_text(self):
        if not self.text.strip() or any(ord(c) < 32 and c not in "\n\r\t" for c in self.text):
            raise ValueError("text must contain content without control characters")
        # Reject lone surrogates before hashing or JSON transport.
        self.text.encode("utf-8")
        return self


class TranslationChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_text: str = Field(min_length=1, max_length=MAX_TEXT)
    translated_text: str = Field(max_length=30000)


class TranslationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_language: Literal["en"] = "en"
    target_language: Literal["zh-Hans"] = "zh-Hans"
    source_text: str = Field(min_length=1, max_length=MAX_TEXT)
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    translated_text: str = Field(min_length=1, max_length=30000)
    chunks: list[TranslationChunk] = Field(min_length=1, max_length=64)
    engine: Literal["ctranslate2-marian", "deepseek-api"] = "ctranslate2-marian"
    engine_version: str = Field(min_length=1, max_length=100)
    model_name: str = Field(default="opus-mt-en-zh", min_length=1, max_length=100)
    model_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    tokenizer_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    inference_seconds: float = Field(ge=0, allow_inf_nan=False)
    numeric_review: NumericReview | None = None

    @model_validator(mode="after")
    def consistent_source_and_translation(self):
        if "".join(chunk.source_text for chunk in self.chunks) != self.source_text:
            raise ValueError("chunk sources must reconstruct the exact input")
        if self.source_sha256 != text_hash(self.source_text):
            raise ValueError("source fingerprint mismatch")
        if self.translated_text != "\n".join(
            chunk.translated_text for chunk in self.chunks if chunk.translated_text
        ):
            raise ValueError("translated chunks must reconstruct the output")
        if any(c.source_text.strip() and not c.translated_text.strip() for c in self.chunks):
            raise ValueError("nonempty source has no translation")
        if self.engine == "ctranslate2-marian" and (
            self.model_sha256 is None or self.tokenizer_sha256 is None
        ):
            raise ValueError("local translation requires model and tokenizer fingerprints")
        if self.engine == "deepseek-api" and (
            self.model_sha256 is not None or self.tokenizer_sha256 is not None
        ):
            raise ValueError("remote translation does not use local model fingerprints")
        if self.numeric_review is not None and self.numeric_review != review_numbers(
            self.source_text, self.translated_text
        ):
            raise ValueError("numeric review must match the exact source and target")
        return self


class TranslationProvider(Protocol):
    def translate(self, text: str) -> TranslationResult: ...


class TranslationUnavailable(Exception):
    pass


class TranslationFailed(Exception):
    pass


class TranslationTimeout(Exception):
    pass

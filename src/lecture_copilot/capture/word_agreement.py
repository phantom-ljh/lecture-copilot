"""Conservative agreement evidence, never a correctness claim or archive correction."""
import time
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.translation.models import text_hash

MAX_AGREEMENT_WORDS = 256


class WordAgreement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    policy: Literal['two-window-prefix-v1'] = 'two-window-prefix-v1'
    matched_word_count: int = Field(ge=0, le=MAX_AGREEMENT_WORDS, strict=True)
    consistent_prefix: str = Field(max_length=8192)
    pending_text: str = Field(max_length=200000)
    previous_source_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    previous_text_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def evidence(self):
        if ((self.previous_source_sha256 is None) != (self.previous_text_sha256 is None)
                or self.matched_word_count > 0 and self.previous_source_sha256 is None):
            raise ValueError('word agreement requires acknowledged prior evidence')
        return self


@dataclass(frozen=True)
class Hypothesis:
    session: str
    start: int
    end: int
    source_sha: str
    text_sha: str
    words: tuple
    received: float


class WordAgreementTracker:
    def __init__(self):
        self.previous = None

    def observe(self, raw, start, session, acknowledged_source=None, acknowledged_text=None):
        now = time.monotonic()
        previous = self.previous
        end = start + round(raw.duration_seconds * 16000)
        count = 0
        eligible = (previous is not None and session == previous.session
                    and now - previous.received < 30
                    and previous.source_sha == acknowledged_source
                    and previous.text_sha == acknowledged_text
                    and previous.start <= start < previous.end < end)
        if raw.words is None or len(raw.words) > MAX_AGREEMENT_WORDS or len(raw.raw_text) > 8192:
            self.clear()
            return WordAgreement(matched_word_count=0, consistent_prefix='', pending_text=raw.raw_text)
        if eligible:
            old = [w for w in previous.words if previous.start / 16000 + w.start_seconds >= start / 16000]
            for word, prior in zip(raw.words, old):
                absolute_start = start / 16000 + word.start_seconds
                absolute_end = start / 16000 + word.end_seconds
                if (word.text != prior.text or min(word.probability, prior.probability) < 0.5
                        or abs(absolute_start - (previous.start / 16000 + prior.start_seconds)) > 0.5
                        or abs(absolute_end - (previous.start / 16000 + prior.end_seconds)) > 0.5
                        or absolute_end > previous.end / 16000
                        or word.end_seconds > raw.duration_seconds - 0.4):
                    break
                count += 1
        prefix = ''.join(w.text for w in raw.words[:count])
        self.previous = Hypothesis(session, start, end, raw.source.sha256, text_hash(raw.raw_text),
                                   tuple(w.model_copy(deep=True) for w in raw.words), now)
        return WordAgreement(matched_word_count=count, consistent_prefix=prefix,
                             pending_text=raw.raw_text[len(prefix):],
                             previous_source_sha256=previous.source_sha if eligible else None,
                             previous_text_sha256=previous.text_sha if eligible else None)

    def clear(self):
        self.previous = None

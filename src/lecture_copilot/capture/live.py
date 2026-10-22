"""Explicit immutable authorization for model work on an open committed prefix."""
import hashlib
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.asr.models import ASRHintReference

# Full 10-, 15- and legacy 30-second segments are eligible while recording.
LIVE_SEGMENT_SAMPLES = (160000, 240000, 480000)


class LivePlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    policy: Literal['committed-live-v1'] = 'committed-live-v1'
    language: Literal['en', 'zh', 'auto'] = 'en'
    translate_chinese: bool = Field(default=False, strict=True)
    summarize_chinese: bool = Field(default=True, strict=True)
    decoding_hints_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def translation_language(self):
        if self.translate_chinese and self.language == 'zh':
            raise ValueError('English-to-Chinese translation requires English or automatic detection')
        return self


class StartLive(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Literal['en', 'zh', 'auto'] = 'en'
    translate_chinese: bool = Field(default=False, strict=True)
    summarize_chinese: bool = Field(default=True, strict=True)
    use_course_hints: bool = False
    course_id: UUID | None = None
    course_version: int | None = Field(default=None, ge=1, strict=True)
    hint_items: list[ASRHintReference] | None = Field(default=None, min_length=1, max_length=16)

    @model_validator(mode='after')
    def explicit_course(self):
        if self.translate_chinese and self.language == 'zh':
            raise ValueError('English-to-Chinese translation requires English or automatic detection')
        if self.use_course_hints:
            if self.language != 'en' or self.course_id is None or self.course_version is None:
                raise ValueError('course hints require a saved version and explicit English')
        elif self.course_id is not None or self.course_version is not None or self.hint_items is not None:
            raise ValueError('course references require explicit hint opt-in')
        return self


def recipe_sha(hints):
    return hashlib.sha256(hints.model_dump_json().encode()).hexdigest() if hints else None


def can_decode_open(capture, sequence, language):
    return (capture.live_plan is not None and capture.live_plan.language == language
            and capture.chunks[sequence].sample_count in LIVE_SEGMENT_SAMPLES)


def can_translate_open(capture, sequence, language):
    return (capture.live_plan is not None and capture.live_plan.translate_chinese
            and 0 <= sequence < capture.chunk_count and can_decode_open(capture, sequence, language))

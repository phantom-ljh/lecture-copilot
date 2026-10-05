"""Explicit immutable authorization for model work on an open committed prefix."""
import hashlib
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LivePlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    policy: Literal['committed-live-v1'] = 'committed-live-v1'
    language: Literal['en', 'zh', 'auto'] = 'en'
    decoding_hints_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class StartLive(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Literal['en', 'zh', 'auto'] = 'en'
    use_course_hints: bool = False
    course_id: UUID | None = None
    course_version: int | None = Field(default=None, ge=1, strict=True)

    @model_validator(mode='after')
    def explicit_course(self):
        if self.use_course_hints:
            if self.language != 'en' or self.course_id is None or self.course_version is None:
                raise ValueError('course hints require a saved version and explicit English')
        elif self.course_id is not None or self.course_version is not None:
            raise ValueError('course references require explicit hint opt-in')
        return self


def recipe_sha(hints):
    return hashlib.sha256(hints.model_dump_json().encode()).hexdigest() if hints else None


def can_decode_open(capture, sequence, language):
    return (capture.live_plan is not None and capture.live_plan.language == language
            and capture.chunks[sequence].sample_count == 480000)

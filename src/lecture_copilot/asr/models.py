import math
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class AudioSource(BaseModel):
    filename: str
    size_bytes: int = Field(gt=0, le=16 * 1024 * 1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CourseBinding(BaseModel):
    course_id: UUID
    course_version: int = Field(ge=1)
    course_name: str
    content_fingerprint: str


class TranscriptSegment(BaseModel):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(max_length=10000)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_seconds < self.start_seconds:
            raise ValueError("segment end precedes start")
        return self


class TranscriptionResult(BaseModel):
    source: AudioSource
    engine: str
    model_name: str
    language: str
    engine_version: str | None = None
    model_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    duration_seconds: float = Field(gt=0, le=300, allow_inf_nan=False)
    inference_seconds: float = Field(ge=0, allow_inf_nan=False)
    segments: list[TranscriptSegment] = Field(max_length=5000)
    raw_text: str = Field(max_length=200000)
    corrected_text: None = None
    course: CourseBinding | None = None

    @model_validator(mode="after")
    def validate_transcript(self):
        if self.raw_text != "".join(segment.text for segment in self.segments):
            raise ValueError("raw text must preserve segment text exactly")
        previous = 0.0
        for segment in self.segments:
            if not math.isfinite(segment.start_seconds) or segment.start_seconds < previous:
                raise ValueError("segment starts must be ordered")
            if segment.end_seconds > self.duration_seconds + 1:
                raise ValueError("segment exceeds audio duration")
            previous = segment.start_seconds
        return self

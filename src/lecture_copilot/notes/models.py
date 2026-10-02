import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.asr.models import AudioSource, CourseBinding, TranscriptionResult
from lecture_copilot.notes.course_links import CourseLinks


class TimeRange(BaseModel):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self):
        if self.start_seconds >= self.end_seconds:
            raise ValueError("range start must precede end")
        return self


class NotesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID = Field(default_factory=uuid4)
    transcript: TranscriptionResult
    time_range: TimeRange | None = None
    max_highlights: int = Field(default=6, ge=1, le=12, strict=True)
    link_course: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def within_audio(self):
        if self.link_course and self.transcript.course is None:
            raise ValueError("course linkage requires a captured course snapshot")
        if self.time_range and self.time_range.end_seconds > self.transcript.duration_seconds:
            raise ValueError("requested range exceeds decoded audio duration")
        # Match the ASR worker's complete-output budget, including audit metadata.
        try:
            encoded = json.dumps(
                self.transcript.model_dump(mode="json"), ensure_ascii=False
            ).encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("transcript must contain valid Unicode text") from exc
        if len(encoded) > 2 * 1024 * 1024:
            raise ValueError("transcript exceeds the 2 MiB output budget")
        return self


class Highlight(BaseModel):
    segment_index: int = Field(ge=0)
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=10000)
    crosses_requested_boundary: bool


WarningCode = Literal[
    "asr_unverified",
    "extractive_selection",
    "range_boundary_segments",
    "timestamp_recovery",
    "no_speech",
    "no_segments_in_range",
]


class NotesResult(BaseModel):
    schema_version: Literal["1"] = "1"
    method: Literal["time-buckets-lexical-v1"] = "time-buckets-lexical-v1"
    request_id: UUID
    source: AudioSource
    source_text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_language: str
    source_duration_seconds: float = Field(gt=0, le=300, allow_inf_nan=False)
    course: CourseBinding | None = None
    time_range: TimeRange
    eligible_segment_count: int = Field(ge=0, le=5000)
    omitted_segment_count: int = Field(ge=0, le=5000)
    highlights: list[Highlight] = Field(max_length=12)
    warnings: list[WarningCode]
    course_links: CourseLinks | None = None

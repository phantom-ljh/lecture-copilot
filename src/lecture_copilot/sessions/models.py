import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.notes.models import NotesRequest, NotesResult
from lecture_copilot.notes.service import validate_notes
from lecture_copilot.translation.models import MAX_RESULT_BYTES, TranslationResult

MAX_BUNDLE_BYTES = 6 * 1024 * 1024


def encoded(value: BaseModel) -> bytes:
    # Unlike JSON escaping, UTF-8 encoding rejects lone surrogates everywhere.
    return json.dumps(
        value.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


class SessionBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1"] = "1"
    source_transcript: TranscriptionResult
    translation: TranslationResult | None = None
    notes: NotesResult | None = None

    @model_validator(mode="after")
    def bound_results(self):
        source = self.source_transcript
        NotesRequest(transcript=source)  # Includes complete-source Unicode/byte budget.
        if self.translation:
            if source.language != "en" or self.translation.source_text != source.raw_text:
                raise ValueError("translation does not belong to source transcript")
            if len(encoded(self.translation)) > MAX_RESULT_BYTES:
                raise ValueError("translation exceeds storage budget")
        if self.notes:
            validate_notes(
                self.notes,
                NotesRequest(
                    request_id=self.notes.request_id,
                    transcript=source,
                    time_range=self.notes.time_range,
                    max_highlights=12,
                    link_course=self.notes.course_links is not None,
                ),
            )
            if self.notes.course_links and self.notes.course_links.course != source.course:
                raise ValueError("course references do not belong to source transcript")
            if len(encoded(self.notes)) > 2 * 1024 * 1024:
                raise ValueError("notes exceed storage budget")
        if len(encoded(self)) > MAX_BUNDLE_BYTES:
            raise ValueError("session exceeds storage budget")
        return self


class SaveSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: UUID
    title: str = Field(min_length=1, max_length=200)
    bundle: SessionBundle

    @model_validator(mode="after")
    def title_text(self):
        if not self.title.strip() or any(ord(c) < 32 for c in self.title):
            raise ValueError("title must contain text without control characters")
        self.title.encode("utf-8")
        return self


class RenameSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    expected_version: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def title_text(self):
        if not self.title.strip() or any(ord(c) < 32 for c in self.title):
            raise ValueError("title must contain text without control characters")
        self.title.encode("utf-8")
        return self


class SavedSession(SaveSession):
    version: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime


class SessionSummary(BaseModel):
    session_id: UUID
    title: str
    version: int
    created_at: datetime
    updated_at: datetime
    course_name: str | None
    duration_seconds: float
    has_translation: bool
    has_notes: bool


class SessionPage(BaseModel):
    items: list[SessionSummary]
    total: int
    limit: int
    offset: int

"""Separate source-bound English-to-Chinese evidence, never speech correction."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.transcripts import ChunkTranscript, Language
from lecture_copilot.translation.models import TranslationRequest, TranslationResult

State = Literal['missing_transcript', 'empty', 'unsupported_language', 'unsupported_text', 'pending', 'completed']
MAX_TRANSLATION_STORAGE_BYTES = 64 * 1024 * 1024


def eligibility(transcript: ChunkTranscript | None) -> State:
    if transcript is None:
        return 'missing_transcript'
    if not transcript.result.raw_text.strip():
        return 'empty'
    if transcript.result.language != 'en':
        return 'unsupported_language'
    try:
        TranslationRequest(text=transcript.result.raw_text)
    except ValueError:
        return 'unsupported_text'
    return 'pending'


class TranslateChunk(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Language = 'en'
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class ChunkTranslation(BaseModel):
    capture_id: UUID
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    requested_language: Language
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start_sample: int = Field(ge=0)
    sample_count: int = Field(gt=0, le=480000)
    created_at: datetime
    translation_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    result: TranslationResult


class TranslationStatus(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    state: State
    source_transcript_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    translation_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class TranslationIndex(BaseModel):
    capture_id: UUID
    language: Language
    chunk_count: int = Field(ge=0, le=MAX_CHUNKS)
    entries: list[TranslationStatus] = Field(max_length=MAX_CHUNKS)

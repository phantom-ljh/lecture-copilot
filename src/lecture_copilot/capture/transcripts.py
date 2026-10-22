"""Source-bound immutable per-chunk ASR evidence; no inferred gap filling or correction."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from lecture_copilot.asr.models import ASRDecodingHints, ASRHintReference, TranscriptionResult
from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.models import RATE, CaptureChunk

Language = Literal["en", "zh", "auto"]
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_TRANSCRIPT_STORAGE_BYTES = 128 * 1024 * 1024


class TranscribeChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Language = "en"


class BindCaptureHints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: UUID
    course_version: int = Field(ge=1, strict=True)
    hint_items: list[ASRHintReference] | None = Field(default=None, min_length=1, max_length=16)


class ChunkTranscript(BaseModel):
    capture_id: UUID
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    requested_language: Language
    start_sample: int = Field(ge=0)
    sample_count: int = Field(gt=0, le=480000)
    created_at: datetime
    result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: TranscriptionResult


class TranscriptStatus(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class TranscriptIndex(BaseModel):
    capture_id: UUID
    language: Language
    chunk_count: int = Field(ge=0, le=MAX_CHUNKS)
    completed: list[TranscriptStatus] = Field(max_length=MAX_CHUNKS)
    decoding_hints: ASRDecodingHints | None = None
    decoding_locked: bool = False


def audio_filename(capture_id: UUID, sequence: int) -> str:
    return f"classroom-{capture_id}-{sequence:03}.wav"


def validate_result(result: TranscriptionResult, capture_id: UUID, chunk: CaptureChunk,
                    language: Language, decoding_hints: ASRDecodingHints | None = None):
    if (result.source.filename != audio_filename(capture_id, chunk.sequence)
            or result.source.size_bytes != chunk.size_bytes
            or result.source.sha256 != chunk.sha256
            or result.duration_seconds != chunk.sample_count / RATE
            or result.course is not None
            or result.decoding_hints != (decoding_hints if language == "en" else None)
            or (language != "auto" and result.language != language)):
        raise ValueError("ASR evidence does not match captured audio")

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from lecture_copilot.asr.models import ASRDecodingHints
from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.live import LivePlan

RATE = 16000
SEGMENT_SAMPLES = RATE * 30
MAX_SAMPLES = RATE * 7200
MAX_CHUNK_BYTES = 44 + 2 * SEGMENT_SAMPLES


class CreateCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capture_id: UUID
    title: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")


class CloseCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_chunks: int = Field(ge=0, le=MAX_CHUNKS)
    state: Literal["completed", "interrupted"]


class CaptureSummary(BaseModel):
    capture_id: UUID
    title: str
    state: Literal["open", "completed", "interrupted"]
    created_at: datetime
    ended_at: datetime | None
    chunk_count: int = Field(ge=0, le=MAX_CHUNKS)
    total_samples: int = Field(ge=0, le=MAX_SAMPLES)
    sample_rate: Literal[16000] = RATE


class CaptureChunk(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    start_sample: int = Field(ge=0, le=MAX_SAMPLES)
    sample_count: int = Field(gt=0, le=SEGMENT_SAMPLES)
    size_bytes: int = Field(gt=44, le=MAX_CHUNK_BYTES)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CaptureDetail(CaptureSummary):
    chunks: list[CaptureChunk] = Field(max_length=MAX_CHUNKS)
    decoding_hints: ASRDecodingHints | None = None
    live_plan: LivePlan | None = None

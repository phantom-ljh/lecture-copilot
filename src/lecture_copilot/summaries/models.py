import hashlib
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.capture.limits import MAX_CHUNKS

WINDOW_CHUNKS = 4
MAX_INPUT_CHARS = 24000
MAX_INPUT_SEGMENTS = 800
MAX_INPUT_BYTES = 256 * 1024
MAX_RESULT_BYTES = 512 * 1024
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Language = Literal['en', 'zh', 'auto']


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class SummarySource(StrictModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    transcript_sha256: Hash
    audio_sha256: Hash
    start_sample: int = Field(ge=0)
    sample_count: int = Field(gt=0, le=480000)
    detected_language: str = Field(min_length=1, max_length=50)
    timestamp_recovery: bool


class Evidence(StrictModel):
    id: str = Field(pattern=r'^\d{1,3}:\d{1,4}$')
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    segment_index: int = Field(ge=0, lt=5000)
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(ge=0)
    text: str = Field(min_length=1, max_length=10000)


class SummaryInput(StrictModel):
    policy: Literal['cited-window-v1'] = 'cited-window-v1'
    capture_id: UUID
    requested_language: Language
    end_sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    sources: list[SummarySource] = Field(min_length=1, max_length=WINDOW_CHUNKS)
    segments: list[Evidence] = Field(max_length=MAX_INPUT_SEGMENTS)

    @model_validator(mode='after')
    def bounded(self):
        if sum(len(segment.text) for segment in self.segments) > MAX_INPUT_CHARS:
            raise ValueError('summary input exceeds character budget')
        if len(self.model_dump_json().encode()) > MAX_INPUT_BYTES:
            raise ValueError('summary input exceeds byte budget')
        return self

    @property
    def sha256(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class SummaryPoint(StrictModel):
    text: str = Field(min_length=1, max_length=500)
    citations: list[str] = Field(min_length=1, max_length=4)


class SummaryDraft(StrictModel):
    points: list[SummaryPoint] = Field(max_length=8)


class SummaryOutput(StrictModel):
    input_sha256: Hash
    draft: SummaryDraft
    engine: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=200)
    request_sha256: Hash
    inference_seconds: float = Field(ge=0)


def validate_draft(draft, source):
    eligible = {segment.id for segment in source.segments}
    if bool(draft.points) != bool(eligible):
        raise ValueError('summary must reflect whether speech is present')
    for point in draft.points:
        if (not point.text.strip() or len(point.citations) != len(set(point.citations))
                or any(citation not in eligible for citation in point.citations)):
            raise ValueError('summary citations must refer to supplied native segments')


class SummaryUnavailable(Exception):
    pass


class SummaryFailed(Exception):
    pass


class SummaryTimeout(Exception):
    pass


def validate_generated_language(draft):
    """Minimum Han presence check, not a language or factual quality score."""
    if any(re.search('[一-鿿]', point.text) is None for point in draft.points):
        raise ValueError('generated summary point must contain Chinese text')

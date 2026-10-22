import hashlib
import math
import unicodedata
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AudioSource(BaseModel):
    filename: str
    size_bytes: int = Field(gt=0, le=16 * 1024 * 1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CourseBinding(BaseModel):
    course_id: UUID
    course_version: int = Field(ge=1)
    course_name: str
    content_fingerprint: str


class ASRHintReference(BaseModel):
    """A reviewed source item, never caller-supplied prompt text."""
    model_config = ConfigDict(extra="forbid")
    category: Literal["glossary", "acronyms"]
    item_index: int = Field(ge=0, strict=True)


class ASRHintPhrase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=120)
    category: Literal["glossary", "acronyms"]
    item_index: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def plain_phrase(self):
        if (self.text != " ".join(self.text.split())
                or any(unicodedata.category(c).startswith("C") for c in self.text)):
            raise ValueError("hint phrases must be normalized plain text")
        self.text.encode("utf-8")
        return self


class ASRDecodingHints(BaseModel):
    """An explicit, bounded decoding recipe; never a transcript correction."""
    model_config = ConfigDict(extra="forbid")
    policy: Literal["confirmed-labels-v1"] = "confirmed-labels-v1"
    course: CourseBinding
    phrases: list[ASRHintPhrase] = Field(min_length=1, max_length=16)
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    omitted_count: int = Field(default=0, ge=0, strict=True)

    @property
    def prompt(self) -> str:
        return ", ".join(item.text for item in self.phrases)

    @model_validator(mode="after")
    def bounded_recipe(self):
        labels = [unicodedata.normalize("NFKC", p.text).casefold() for p in self.phrases]
        if len(set(labels)) != len(labels) or len(self.prompt) > 400:
            raise ValueError("hint recipe exceeds budget or repeats phrases")
        if hashlib.sha256(self.prompt.encode("utf-8")).hexdigest() != self.prompt_sha256:
            raise ValueError("hint prompt fingerprint differs")
        return self


class TranscriptSegment(BaseModel):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(max_length=10000)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_seconds < self.start_seconds:
            raise ValueError("segment end precedes start")
        return self


class TranscriptWord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=512)
    probability: float = Field(ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_seconds < self.start_seconds or not self.text.strip():
            raise ValueError("invalid aligned word")
        return self


class TimestampRecovery(BaseModel):
    reason: Literal["segment_exceeds_duration"] = "segment_exceeds_duration"
    selected_method: Literal["word_alignment"] = "word_alignment"
    original_segments: list[TranscriptSegment] = Field(min_length=1, max_length=5000)
    original_raw_text: str = Field(max_length=200000)

    @model_validator(mode="after")
    def preserve_original(self):
        if self.original_raw_text != "".join(s.text for s in self.original_segments):
            raise ValueError("original raw text must preserve segment text exactly")
        if any(
            a.start_seconds > b.start_seconds
            for a, b in zip(self.original_segments, self.original_segments[1:])
        ):
            raise ValueError("original segment starts must be ordered")
        return self


class ASRDecodeTiming(BaseModel):
    """Native stage timing and decode-mode receipts; no transcript or hints."""
    model_config = ConfigDict(extra="forbid")
    first_pass_seconds: float = Field(ge=0, allow_inf_nan=False)
    first_pass_word_alignment: bool = Field(default=False, strict=True)
    text_token_decode: bool = Field(default=False, strict=True)
    vad_policy: Literal['native', 'retain_quiet'] = 'native'
    vad_retained_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    alignment_retry_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)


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
    words: list[TranscriptWord] | None = Field(default=None, max_length=10000)
    corrected_text: None = None
    course: CourseBinding | None = None
    timestamp_recovery: TimestampRecovery | None = None
    decode_timing: ASRDecodeTiming | None = None
    decoding_hints: ASRDecodingHints | None = None

    @model_validator(mode="after")
    def validate_transcript(self):
        if (self.decoding_hints is not None and self.course is not None
                and self.decoding_hints.course != self.course):
            raise ValueError("decoding hints belong to a different course snapshot")
        if self.decode_timing is not None:
            if (self.decode_timing.vad_retained_seconds is not None
                    and self.decode_timing.vad_retained_seconds > self.duration_seconds):
                raise ValueError('VAD retained duration exceeds source audio')
            if self.decode_timing.vad_policy != 'native' and not self.decode_timing.text_token_decode:
                raise ValueError('experimental VAD receipt requires text decoding')
            if self.decode_timing.text_token_decode and (
                    self.language != 'en' or self.duration_seconds > 15):
                raise ValueError('text-token decode requires a short English window')
            retried = self.decode_timing.alignment_retry_seconds is not None
            if retried != (self.timestamp_recovery is not None):
                raise ValueError("decode timing must describe the selected recovery")
            if (self.decode_timing.first_pass_seconds +
                    (self.decode_timing.alignment_retry_seconds or 0) > self.inference_seconds):
                raise ValueError("decode stages cannot exceed inference time")
        if self.timestamp_recovery is not None:
            if not any(
                s.end_seconds > self.duration_seconds + 1
                for s in self.timestamp_recovery.original_segments
            ):
                raise ValueError("timestamp recovery requires an original duration overrun")
            if not self.segments or not self.raw_text.strip():
                raise ValueError("timestamp recovery cannot discard all detected speech")
        if self.raw_text != "".join(segment.text for segment in self.segments):
            raise ValueError("raw text must preserve segment text exactly")
        if self.words is not None:
            if "".join(word.text for word in self.words) != self.raw_text:
                raise ValueError("aligned words must preserve raw text exactly")
            previous_word = 0.0
            for word in self.words:
                if word.start_seconds < previous_word or word.end_seconds > self.duration_seconds:
                    raise ValueError("aligned word range exceeds audio or order")
                previous_word = word.start_seconds
        previous = 0.0
        for segment in self.segments:
            if not math.isfinite(segment.start_seconds) or segment.start_seconds < previous:
                raise ValueError("segment starts must be ordered")
            if segment.end_seconds > self.duration_seconds + 1:
                raise ValueError("segment exceeds audio duration")
            previous = segment.start_seconds
        return self

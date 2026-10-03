"""Independent original-byte attachments; archive JSON remains schema 1."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from lecture_copilot.asr.models import AudioSource

MAX_AUDIO_BYTES = 16 * 1024 * 1024
AudioMediaType = Literal["audio/wav", "audio/webm", "audio/ogg", "audio/mp4"]


def media_type(data: bytes) -> AudioMediaType:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:4] == b"\x1aE\xdf\xa3":
        return "audio/webm"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    raise ValueError("unsupported original audio container")


class SessionAudioInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: UUID
    source: AudioSource
    stored: bool
    media_type: AudioMediaType | None = None

    @model_validator(mode="after")
    def presence(self):
        if self.stored != (self.media_type is not None):
            raise ValueError("audio presence metadata mismatch")
        return self

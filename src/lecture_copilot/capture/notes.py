"""Fixed six-excerpt profile, pinned to immutable classroom ASR evidence."""
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.transcripts import Language
from lecture_copilot.notes.models import NotesRequest, NotesResult
from lecture_copilot.notes.service import validate_notes

MAX_NOTES_BYTES = 512 * 1024
MAX_NOTES_STORAGE_BYTES = 64 * 1024 * 1024
State = Literal['missing_transcript', 'pending', 'completed']


class ExtractChunk(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Language = 'en'
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class ChunkNotes(BaseModel):
    capture_id: UUID
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    requested_language: Language
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start_sample: int = Field(ge=0)
    sample_count: int = Field(gt=0, le=480000)
    created_at: datetime
    notes_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    result: NotesResult


class NotesStatus(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    state: State
    source_transcript_sha256: str | None = None
    notes_sha256: str | None = None


class NotesIndex(BaseModel):
    capture_id: UUID
    language: Language
    chunk_count: int = Field(ge=0, le=MAX_CHUNKS)
    entries: list[NotesStatus] = Field(max_length=MAX_CHUNKS)


def notes_request(transcript):
    # Stable request identity also verifies the profile when reading stored results.
    identity = f'notes-v1:{transcript.sequence}:{transcript.requested_language}:{transcript.result_sha256}'
    return NotesRequest(request_id=uuid5(transcript.capture_id, identity),
                        transcript=transcript.result.model_copy(deep=True), max_highlights=6)


def verify_notes(result, transcript):
    if result.course_links is not None:
        raise ValueError('classroom notes cannot supply course evidence')
    validate_notes(result, notes_request(transcript))


class NotesFailed(Exception):
    pass


def extract_chunk(repository, service, capture_id, sequence, language, source_sha256):
    from lecture_copilot.sessions.repository import SessionConflict, SessionNotFound
    transcript = repository.transcript(capture_id, sequence, language)
    if transcript is None:
        raise SessionNotFound
    if transcript.result_sha256 != source_sha256:
        raise SessionConflict
    previous = repository.notes(capture_id, sequence, language)
    if previous:
        return previous
    if repository.load(capture_id).state == 'open':
        raise SessionConflict
    try:
        output = service.extract(notes_request(transcript))
        result = NotesResult.model_validate_json(output.model_dump_json())
        verify_notes(result, transcript)
    except (TypeError, ValueError, AttributeError) as exc:
        raise NotesFailed from exc
    return repository.save_notes(capture_id, sequence, language, source_sha256, result)

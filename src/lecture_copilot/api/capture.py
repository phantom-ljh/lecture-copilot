from typing import Annotated, Literal
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response

from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.api.sessions import storage
from lecture_copilot.api.transcription import get_transcription_service, limiter
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.capture.models import (
    MAX_CHUNK_BYTES,
    CaptureDetail,
    CaptureSummary,
    CloseCapture,
    CreateCapture,
)
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.transcripts import (
    ChunkTranscript,
    Language,
    TranscribeChunk,
    TranscriptIndex,
)
from lecture_copilot.config import settings

router = APIRouter(prefix="/captures", tags=["classroom capture"], route_class=PrivateRoute)


def get_capture_repository():
    # Separate tables share the private archive database, not the completed-transcript schema.
    return SQLiteCaptureRepository(settings.session_database_path)


Repository = Annotated[SQLiteCaptureRepository, Depends(get_capture_repository)]
Sequence = Annotated[int, Path(ge=0, lt=240)]


@router.post("", response_model=CaptureDetail)
def create_capture(request: CreateCapture, repository: Repository):
    return storage(lambda: repository.create(request))


@router.get("", response_model=list[CaptureSummary])
def list_captures(repository: Repository, offset: Annotated[int, Query(ge=0)] = 0,
                  limit: Annotated[int, Query(ge=1, le=50)] = 20):
    return storage(lambda: repository.list(offset, limit))


@router.get("/{capture_id}", response_model=CaptureDetail)
def load_capture(capture_id: UUID, repository: Repository):
    return storage(lambda: repository.load(capture_id))


@router.put("/{capture_id}/chunks/{sequence}", response_model=CaptureDetail)
async def append_capture(capture_id: UUID, sequence: Sequence, request: Request,
                         repository: Repository):
    if request.headers.get("content-type", "").split(";")[0] != "audio/wav":
        raise HTTPException(415, "canonical PCM WAV required")
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > MAX_CHUNK_BYTES:
            raise HTTPException(413, "audio segment exceeds 30 seconds")
        data.extend(block)
    return await anyio.to_thread.run_sync(
        lambda: storage(lambda: repository.append(capture_id, sequence, bytes(data)))
    )


@router.get("/{capture_id}/chunks/{sequence}/audio")
def capture_audio(capture_id: UUID, sequence: Sequence, repository: Repository):
    data = storage(lambda: repository.audio(capture_id, sequence))
    return Response(data, media_type="audio/wav", headers={
        "Content-Disposition": f'attachment; filename="classroom-{capture_id}-{sequence:03}.wav"',
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/{capture_id}/close", response_model=CaptureDetail)
def close_capture(capture_id: UUID, request: CloseCapture, repository: Repository):
    return storage(lambda: repository.close(capture_id, request))


@router.delete("/{capture_id}", status_code=204)
def delete_capture(capture_id: UUID, repository: Repository,
                   expected_chunks: Annotated[int, Query(ge=0, le=240)]):
    storage(lambda: repository.delete(capture_id, expected_chunks))
    return Response(status_code=204)


@router.get("/{capture_id}/transcripts", response_model=TranscriptIndex)
def capture_transcript_index(capture_id: UUID, repository: Repository, language: Language = "en"):
    return storage(lambda: repository.transcript_index(capture_id, language))


@router.get("/{capture_id}/transcripts/export")
def export_capture_transcripts(capture_id: UUID, repository: Repository,
                              language: Language = "en", format: Literal["json", "txt"] = "json"):
    data = storage(lambda: repository.export_transcripts(capture_id, language, format))
    return Response(data, media_type="application/json" if format == "json" else "text/plain",
                    headers={"Content-Disposition":
                             f'attachment; filename="classroom-{capture_id}-{language}.{format}"',
                             "X-Content-Type-Options": "nosniff"})


@router.get("/{capture_id}/chunks/{sequence}/transcript", response_model=ChunkTranscript)
def load_capture_transcript(capture_id: UUID, sequence: Sequence, repository: Repository,
                            language: Language = "en"):
    result = storage(lambda: repository.transcript(capture_id, sequence, language))
    if result is None:
        raise HTTPException(404, "audio segment has no stored transcript for this language")
    return result


@router.post("/{capture_id}/chunks/{sequence}/transcript", response_model=ChunkTranscript)
async def generate_capture_transcript(
    capture_id: UUID, sequence: Sequence, payload: TranscribeChunk, repository: Repository,
    service: Annotated[IsolatedTranscriptionService, Depends(get_transcription_service)],
):
    # Cached results can be read without waiting for another recording's model inference.
    existing = await anyio.to_thread.run_sync(
        lambda: storage(lambda: repository.transcript(capture_id, sequence, payload.language))
    )
    if existing is not None:
        return existing
    try:
        async with limiter:
            # Recheck under the SAME limiter used by the short recorder before invoking ASR.
            return await anyio.to_thread.run_sync(
                lambda: storage(lambda: transcribe_chunk(
                    repository, service, capture_id, sequence, payload.language))
            )
    except AudioError as exc:
        raise HTTPException(422, "captured audio cannot be transcribed with this language") from exc
    except ASRUnavailable as exc:
        raise HTTPException(503, "local ASR model, package or FFmpeg is unavailable") from exc
    except ASRTimeout as exc:
        raise HTTPException(504, "audio decoding or ASR exceeded time limit") from exc
    except ASRFailed as exc:
        raise HTTPException(502, "ASR failed; saved original audio is unchanged") from exc

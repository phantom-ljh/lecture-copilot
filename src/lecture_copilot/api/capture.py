from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response

from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.api.sessions import storage
from lecture_copilot.capture.models import (
    MAX_CHUNK_BYTES,
    CaptureDetail,
    CaptureSummary,
    CloseCapture,
    CreateCapture,
)
from lecture_copilot.capture.repository import SQLiteCaptureRepository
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

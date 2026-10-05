from functools import partial
from typing import Annotated, Literal
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from lecture_copilot.api.courses import Repository, current_course, private_response
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.asr.hints import build_decoding_hints
from lecture_copilot.asr.models import CourseBinding, TranscriptionResult
from lecture_copilot.asr.service import IsolatedTranscriptionService

router = APIRouter(prefix="/audio", tags=["audio"], dependencies=[Depends(private_response)])
limiter = anyio.CapacityLimiter(1)


def get_transcription_service(request: Request) -> IsolatedTranscriptionService:
    service = getattr(request.app.state, "transcription_service", None)
    if service is None:
        raise HTTPException(503, "transcription service lifecycle is unavailable")
    return service


@router.post("/transcribe", response_model=TranscriptionResult)
async def transcribe_audio(
    repository: Repository,
    service: Annotated[IsolatedTranscriptionService, Depends(get_transcription_service)],
    file: Annotated[UploadFile, File()],
    language: Annotated[Literal["en", "zh", "auto"], Form()] = "en",
    course_id: Annotated[UUID | None, Form()] = None,
    course_version: Annotated[int | None, Form(ge=1)] = None,
    use_course_hints: Annotated[bool, Form()] = False,
) -> TranscriptionResult:
    binding = None
    hints = None
    if use_course_hints and (course_id is None or language != "en"):
        raise HTTPException(422, "course hints require a saved course and explicit English")
    if (course_id is None) != (course_version is None):
        raise HTTPException(422, "course ID and version must be supplied together")
    if course_id is not None:
        course = await anyio.to_thread.run_sync(
            current_course, course_id, course_version, repository
        )
        binding = CourseBinding(
            course_id=course_id,
            course_version=course.version,
            course_name=course.original_pack.course_name,
            content_fingerprint=course.original_pack.content_fingerprint,
        )
        if use_course_hints:
            try:
                hints = build_decoding_hints(course)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
    content = await file.read(16 * 1024 * 1024 + 1)
    if len(content) > 16 * 1024 * 1024:
        raise HTTPException(413, "audio exceeds 16 MiB")
    try:
        call = partial(service.transcribe, file.filename or "", content, language)
        if hints is not None:
            call = partial(call, decoding_hints=hints)
        result = await anyio.to_thread.run_sync(call, limiter=limiter)
        if result.decoding_hints != hints:
            raise ASRFailed("ASR decoding recipe differs from request")
        result.course = binding
        return result
    except AudioError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ASRUnavailable as exc:
        raise HTTPException(503, "local ASR model, package or FFmpeg is unavailable") from exc
    except ASRTimeout as exc:
        raise HTTPException(504, "audio decoding or ASR exceeded time limit") from exc
    except ASRFailed as exc:
        raise HTTPException(502, "ASR failed; original audio remains downloadable") from exc

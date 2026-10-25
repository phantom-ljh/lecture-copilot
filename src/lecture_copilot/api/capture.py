from typing import Annotated, Literal
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response

from lecture_copilot.api.courses import Repository as CourseRepository
from lecture_copilot.api.courses import current_course
from lecture_copilot.api.notes import get_notes_service
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.api.sessions import storage
from lecture_copilot.api.transcription import get_transcription_service, limiter
from lecture_copilot.api.translation import get_translation_service, translation_slot
from lecture_copilot.api.translation import worker_limiter as translation_worker_limiter
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.asr.hint_policy import UNSUPPORTED_HINT_MESSAGE, ASRHintsUnsupported
from lecture_copilot.asr.hints import build_decoding_hints
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.capture.bilingual_search import BilingualSearchPage
from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.live import StartLive
from lecture_copilot.capture.models import (
    MAX_CHUNK_BYTES,
    CaptureDetail,
    CaptureSummary,
    CloseCapture,
    CreateCapture,
)
from lecture_copilot.capture.notes import (
    ChunkNotes,
    ExtractChunk,
    NotesFailed,
    NotesIndex,
    extract_chunk,
)
from lecture_copilot.capture.overview import OverviewPage, OverviewRequest
from lecture_copilot.capture.progress import CaptionProgress, caption_progress
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.capture.search import SearchPage, SearchRequest
from lecture_copilot.capture.transcription import transcribe_chunk
from lecture_copilot.capture.transcripts import (
    BindCaptureHints,
    ChunkTranscript,
    Language,
    TranscribeChunk,
    TranscriptIndex,
)
from lecture_copilot.capture.translation_service import translate_chunk
from lecture_copilot.capture.translations import ChunkTranslation, TranslateChunk, TranslationIndex
from lecture_copilot.config import settings
from lecture_copilot.notes.service import NotesExtractor
from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.service import IsolatedTranslationService

router = APIRouter(prefix="/captures", tags=["classroom capture"], route_class=PrivateRoute)


def get_capture_repository():
    # Separate tables share the private archive database, not the completed-transcript schema.
    return SQLiteCaptureRepository(settings.session_database_path)


Repository = Annotated[SQLiteCaptureRepository, Depends(get_capture_repository)]
Sequence = Annotated[int, Path(ge=0, lt=MAX_CHUNKS)]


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
                   expected_chunks: Annotated[int, Query(ge=0, le=MAX_CHUNKS)]):
    storage(lambda: repository.delete(capture_id, expected_chunks))
    return Response(status_code=204)


@router.get("/{capture_id}/transcripts", response_model=TranscriptIndex)
def capture_transcript_index(capture_id: UUID, repository: Repository, language: Language = "en"):
    return storage(lambda: repository.transcript_index(capture_id, language))


@router.get("/{capture_id}/progress", response_model=CaptionProgress)
def capture_caption_progress(capture_id: UUID, repository: Repository, language: Language = "en",
                             include_translation: bool = False):
    return storage(lambda: caption_progress(repository, capture_id, language, include_translation))


@router.post('/{capture_id}/live-plan', response_model=CaptureDetail)
def start_capture_live(capture_id: UUID, payload: StartLive, repository: Repository, courses: CourseRepository):
    hints = None
    if payload.use_course_hints:
        course = current_course(payload.course_id, payload.course_version, courses)
        hints = storage(lambda: build_decoding_hints(course, payload.hint_items))
    return storage(lambda: repository.start_live(capture_id, payload.language, hints, translate_chinese=payload.translate_chinese, summarize_chinese=payload.summarize_chinese))


@router.post("/{capture_id}/decoding-hints", response_model=CaptureDetail)
def bind_capture_hints(capture_id: UUID, payload: BindCaptureHints,
                       repository: Repository, courses: CourseRepository):
    course = current_course(payload.course_id, payload.course_version, courses)
    return storage(lambda: repository.bind_decoding(capture_id, build_decoding_hints(course, payload.hint_items)))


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
    except ASRHintsUnsupported as exc:
        raise HTTPException(422, UNSUPPORTED_HINT_MESSAGE) from exc
    except AudioError as exc:
        raise HTTPException(422, "captured audio cannot be transcribed with this language") from exc
    except ASRUnavailable as exc:
        raise HTTPException(503, "local ASR model, package or FFmpeg is unavailable") from exc
    except ASRTimeout as exc:
        raise HTTPException(504, "audio decoding or ASR exceeded time limit") from exc
    except ASRFailed as exc:
        raise HTTPException(502, "ASR failed; saved original audio is unchanged") from exc


@router.get('/{capture_id}/translations', response_model=TranslationIndex)
def capture_translation_index(capture_id: UUID, repository: Repository, language: Language = 'en'):
    return storage(lambda: repository.translation_index(capture_id, language))


@router.get('/{capture_id}/chunks/{sequence}/translation', response_model=ChunkTranslation)
def load_capture_translation(capture_id: UUID, sequence: Sequence, repository: Repository,
                             language: Language = 'en'):
    result = storage(lambda: repository.translation(capture_id, sequence, language))
    if result is None:
        raise HTTPException(404, 'audio segment has no saved translation for this source collection')
    return result


@router.post('/{capture_id}/chunks/{sequence}/translation', response_model=ChunkTranslation)
async def generate_capture_translation(capture_id: UUID, sequence: Sequence, payload: TranslateChunk,
    repository: Repository,
    service: Annotated[IsolatedTranslationService, Depends(get_translation_service)],
):
    existing = await anyio.to_thread.run_sync(
        lambda: storage(lambda: repository.translation(capture_id, sequence, payload.language)))
    if existing:
        if existing.source_transcript_sha256 != payload.source_transcript_sha256:
            raise HTTPException(409, 'source transcript changed')
        return existing
    try:
        async with translation_slot():
            return await anyio.to_thread.run_sync(lambda: storage(lambda: translate_chunk(
                repository, service, capture_id, sequence, payload.language,
                payload.source_transcript_sha256)), limiter=translation_worker_limiter)
    except TranslationUnavailable as exc:
        raise HTTPException(503, 'local translation model or package unavailable') from exc
    except TranslationTimeout as exc:
        raise HTTPException(504, 'translation exceeded time limit') from exc
    except TranslationFailed as exc:
        raise HTTPException(502, 'translation failed; original transcript unchanged') from exc


@router.get('/{capture_id}/translations/export')
def export_capture_translations(capture_id: UUID, repository: Repository,
                                language: Language = 'en', format: Literal['json', 'txt'] = 'json'):
    data = storage(lambda: repository.export_translations(capture_id, language, format))
    return Response(data, media_type='application/json' if format == 'json' else 'text/plain',
                    headers={'Content-Disposition':
                             f'attachment; filename="classroom-bilingual-{capture_id}-{language}.{format}"',
                             'X-Content-Type-Options': 'nosniff'})


@router.get('/{capture_id}/notes', response_model=NotesIndex)
def capture_notes_index(capture_id: UUID, repository: Repository, language: Language = 'en'):
    return storage(lambda: repository.notes_index(capture_id, language))


@router.get('/{capture_id}/chunks/{sequence}/notes', response_model=ChunkNotes)
def load_capture_notes(capture_id: UUID, sequence: Sequence, repository: Repository,
                       language: Language = 'en'):
    result = storage(lambda: repository.notes(capture_id, sequence, language))
    if result is None:
        raise HTTPException(404, 'audio segment has no saved notes for this source collection')
    return result


@router.post('/{capture_id}/chunks/{sequence}/notes', response_model=ChunkNotes)
def generate_capture_notes(capture_id: UUID, sequence: Sequence, payload: ExtractChunk,
                           repository: Repository,
                           service: Annotated[NotesExtractor, Depends(get_notes_service)]):
    try:
        return storage(lambda: extract_chunk(repository, service, capture_id, sequence,
                                             payload.language, payload.source_transcript_sha256))
    except NotesFailed as exc:
        raise HTTPException(502, 'notes failed source verification; original transcript unchanged') from exc


@router.get('/{capture_id}/notes/export')
def export_capture_notes(capture_id: UUID, repository: Repository,
                         language: Language = 'en', format: Literal['json', 'txt'] = 'json'):
    data = storage(lambda: repository.export_notes(capture_id, language, format))
    return Response(data, media_type='application/json' if format == 'json' else 'text/plain',
                    headers={'Content-Disposition':
                             f'attachment; filename="classroom-notes-{capture_id}-{language}.{format}"',
                             'X-Content-Type-Options': 'nosniff'})



@router.post('/{capture_id}/transcripts/search', response_model=SearchPage)
def search_capture_transcripts(capture_id: UUID, request: SearchRequest, repository: Repository):
    try:
        return storage(lambda: repository.search_transcripts(capture_id, request))
    except ValueError as exc:
        raise HTTPException(422, 'time range exceeds saved audio duration') from exc


@router.post("/{capture_id}/translations/search", response_model=BilingualSearchPage)
def search_capture_translations(capture_id: UUID, request: SearchRequest, repository: Repository):
    return storage(lambda: repository.search_translations(capture_id, request))


@router.post("/{capture_id}/overview", response_model=OverviewPage)
def capture_overview(capture_id: UUID, request: OverviewRequest, repository: Repository):
    return storage(lambda: repository.overview(capture_id, request))

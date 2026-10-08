from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Path, Response

from lecture_copilot.api.capture import Repository
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.api.sessions import storage
from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.summaries import (
    GenerateSummary,
    SavedSummary,
    SummaryIndex,
    generate_summary,
)
from lecture_copilot.capture.transcripts import Language
from lecture_copilot.config import settings
from lecture_copilot.summaries.models import SummaryFailed, SummaryTimeout, SummaryUnavailable
from lecture_copilot.summaries.provider import SummaryGenerator
from lecture_copilot.summaries.service import IsolatedSummaryService

router = APIRouter(prefix='/captures', tags=['cited summaries'], route_class=PrivateRoute)
limiter = anyio.CapacityLimiter(1)
End = Annotated[int, Path(ge=0, lt=MAX_CHUNKS)]


def get_summary_service():
    return IsolatedSummaryService(settings.summary_endpoint, settings.summary_model_name, settings.summary_timeout_seconds)


@router.get('/{capture_id}/summaries', response_model=SummaryIndex)
def summary_index(capture_id: UUID, repository: Repository, language: Language = 'en'):
    return storage(lambda: repository.summary_index(capture_id, language))


@router.get('/{capture_id}/summaries/export')
def export_summaries(capture_id: UUID, repository: Repository, language: Language = 'en'):
    data = storage(lambda: repository.export_summaries(capture_id, language))
    return Response(data, media_type='application/json', headers={
        'Content-Disposition': f'attachment; filename="classroom-{capture_id}-{language}-summaries.json"',
        'X-Content-Type-Options': 'nosniff'})


@router.get('/{capture_id}/summaries/{end_sequence}', response_model=SavedSummary)
def load_summary(capture_id: UUID, end_sequence: End, repository: Repository, language: Language = 'en'):
    saved = storage(lambda: repository.summary(capture_id, end_sequence, language))
    if saved is None:
        raise HTTPException(404, 'summary not saved')
    return saved


@router.post('/{capture_id}/summaries/{end_sequence}', response_model=SavedSummary)
async def create_summary(capture_id: UUID, end_sequence: End, payload: GenerateSummary,
                         repository: Repository, service: Annotated[SummaryGenerator, Depends(get_summary_service)]):
    try:
        return await anyio.to_thread.run_sync(lambda: storage(lambda: generate_summary(
            repository, service, capture_id, end_sequence, payload.language, payload.input_sha256)), limiter=limiter)
    except SummaryUnavailable as exc:
        raise HTTPException(503, 'local summary model endpoint is not configured') from exc
    except SummaryTimeout as exc:
        raise HTTPException(504, 'summary request exceeded time limit') from exc
    except SummaryFailed as exc:
        raise HTTPException(502, 'summary generation or citation validation failed; source text unchanged') from exc

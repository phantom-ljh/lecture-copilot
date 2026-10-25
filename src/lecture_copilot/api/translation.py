from contextlib import asynccontextmanager
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request

from lecture_copilot.api.courses import private_response
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.service import IsolatedTranslationService

router = APIRouter(
    route_class=PrivateRoute,
    prefix="/translation",
    tags=["translation"],
    dependencies=[Depends(private_response)],
)
limiter = anyio.CapacityLimiter(1)
admission = anyio.CapacityLimiter(2)
worker_limiter = anyio.CapacityLimiter(1)
MAX_QUEUE_WAIT_SECONDS = 2


def translation_busy():
    return HTTPException(429, 'translation busy; original transcript retained; retry later',
                         headers={'Retry-After': '1'})


@asynccontextmanager
async def translation_slot():
    """One executing job plus one bounded waiter, shared by both formal routes."""
    try:
        admission.acquire_nowait()
    except anyio.WouldBlock as exc:
        raise translation_busy() from exc
    acquired = False
    try:
        with anyio.move_on_after(MAX_QUEUE_WAIT_SECONDS):
            await limiter.acquire()
            acquired = True
        if not acquired:
            raise translation_busy()
        # to_thread.run_sync callers retain this slot through shielded completion.
        yield
    finally:
        if acquired:
            limiter.release()
        admission.release()


def get_translation_service(request: Request) -> IsolatedTranslationService:
    service = getattr(request.app.state, "translation_service", None)
    if service is None:
        raise HTTPException(503, "translation service lifecycle is unavailable")
    return service


@router.post("/translate", response_model=TranslationResult)
async def translate_text(
    request: TranslationRequest,
    service: Annotated[IsolatedTranslationService, Depends(get_translation_service)],
) -> TranslationResult:
    try:
        async with translation_slot():
            result = await anyio.to_thread.run_sync(service.translate, request.text,
                                                    limiter=worker_limiter)
        if result.source_text != request.text:
            raise TranslationFailed()
        result.numeric_review = review_numbers(result.source_text, result.translated_text)
        return result
    except TranslationUnavailable as exc:
        raise HTTPException(503, "local translation model or package is unavailable") from exc
    except TranslationTimeout as exc:
        raise HTTPException(504, "translation exceeded time limit") from exc
    except TranslationFailed as exc:
        raise HTTPException(502, "translation failed; original transcript is unchanged") from exc

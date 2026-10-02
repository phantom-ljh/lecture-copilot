from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from lecture_copilot.api.courses import private_response
from lecture_copilot.config import settings
from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.service import IsolatedTranslationService


class PrivateTranslationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private_handler(request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                # Do not echo private input (or invalid Unicode) into validation responses.
                errors = [
                    {key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()
                ]
                response = JSONResponse(status_code=422, content={"detail": errors})
            except HTTPException as exc:
                response = await http_exception_handler(request, exc)
            response.headers["Cache-Control"] = "no-store"
            return response

        return private_handler


router = APIRouter(
    route_class=PrivateTranslationRoute,
    prefix="/translation",
    tags=["translation"],
    dependencies=[Depends(private_response)],
)
limiter = anyio.CapacityLimiter(1)


def get_translation_service() -> IsolatedTranslationService:
    return IsolatedTranslationService(
        settings.translation_model_path, settings.translation_timeout_seconds
    )


@router.post("/translate", response_model=TranslationResult)
async def translate_text(
    request: TranslationRequest,
    service: Annotated[IsolatedTranslationService, Depends(get_translation_service)],
) -> TranslationResult:
    try:
        result = await anyio.to_thread.run_sync(service.translate, request.text, limiter=limiter)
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

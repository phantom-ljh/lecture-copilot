from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException

from lecture_copilot.api.courses import private_response
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.config import settings
from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationProvider,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.remote import DeepSeekTranslationService
from lecture_copilot.translation.service import IsolatedTranslationService

router = APIRouter(
    route_class=PrivateRoute,
    prefix="/translation",
    tags=["translation"],
    dependencies=[Depends(private_response)],
)
limiter = anyio.CapacityLimiter(1)


def get_translation_service() -> TranslationProvider:
    if settings.translation_engine == "deepseek":
        return DeepSeekTranslationService(
            settings.deepseek_api_key,
            settings.deepseek_base_url,
            settings.deepseek_model,
            settings.translation_timeout_seconds,
        )
    return IsolatedTranslationService(
        settings.translation_model_path, settings.translation_timeout_seconds
    )


@router.post("/translate", response_model=TranslationResult)
async def translate_text(
    request: TranslationRequest,
    service: Annotated[TranslationProvider, Depends(get_translation_service)],
) -> TranslationResult:
    try:
        result = await anyio.to_thread.run_sync(service.translate, request.text, limiter=limiter)
        if result.source_text != request.text:
            raise TranslationFailed()
        result.numeric_review = review_numbers(result.source_text, result.translated_text)
        return result
    except TranslationUnavailable as exc:
        raise HTTPException(503, "translation model or package is unavailable") from exc
    except TranslationTimeout as exc:
        raise HTTPException(504, "translation exceeded time limit") from exc
    except TranslationFailed as exc:
        raise HTTPException(502, "translation failed; original transcript is unchanged") from exc

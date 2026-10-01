from fastapi import APIRouter

from lecture_copilot import __version__
from lecture_copilot.config import settings
from lecture_copilot.models import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(service=settings.app_name, version=__version__)

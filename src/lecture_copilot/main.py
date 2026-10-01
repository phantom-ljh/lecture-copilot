from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from lecture_copilot.api.context import router as context_router
from lecture_copilot.api.courses import router as courses_router
from lecture_copilot.api.health import router as health_router
from lecture_copilot.api.ingestion import router as ingestion_router
from lecture_copilot.api.transcription import router as transcription_router
from lecture_copilot.api.ui import WEB_DIRECTORY
from lecture_copilot.api.ui import router as ui_router
from lecture_copilot.config import settings

app = FastAPI(
    title=settings.app_name,
    version="0.0.1",
    description="Context-first AI lecture copilot API",
)

app.include_router(health_router, prefix=settings.api_prefix)
app.include_router(ingestion_router, prefix=settings.api_prefix)
app.include_router(context_router, prefix=settings.api_prefix)
app.include_router(courses_router, prefix=settings.api_prefix)
app.include_router(transcription_router, prefix=settings.api_prefix)
app.include_router(ui_router)
app.mount("/assets", StaticFiles(directory=WEB_DIRECTORY), name="assets")

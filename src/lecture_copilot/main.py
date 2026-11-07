from contextlib import asynccontextmanager
from functools import partial

import anyio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from lecture_copilot import __version__
from lecture_copilot.api.capture import router as capture_router
from lecture_copilot.api.context import router as context_router
from lecture_copilot.api.courses import router as courses_router
from lecture_copilot.api.health import router as health_router
from lecture_copilot.api.ingestion import router as ingestion_router
from lecture_copilot.api.notes import router as notes_router
from lecture_copilot.api.online_asr import router as online_asr_router
from lecture_copilot.api.preview import router as preview_router
from lecture_copilot.api.sessions import router as sessions_router
from lecture_copilot.api.summaries import router as summaries_router
from lecture_copilot.api.transcription import router as transcription_router
from lecture_copilot.api.translation import router as translation_router
from lecture_copilot.api.ui import WEB_DIRECTORY
from lecture_copilot.api.ui import router as ui_router
from lecture_copilot.asr.online_service import OnlineProcess
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_text_formal_worker
from lecture_copilot.capture.preview import PreviewRuntime
from lecture_copilot.capture.progress_compression import CaptionProgressCompression
from lecture_copilot.config import settings
from lecture_copilot.network import NetworkWorkspace
from lecture_copilot.translation.service import IsolatedTranslationService
from lecture_copilot.translation.warm_service import WarmTranslationService


@asynccontextmanager
async def lifespan(application: FastAPI):
    service_type = WarmTranscriptionService if settings.asr_reuse_worker else IsolatedTranscriptionService
    options = {'worker_target': serve_text_formal_worker} if settings.enable_formal_text_decode else {}
    service = service_type(settings.asr_model_path, settings.asr_timeout_seconds, **options)
    translation_type = (WarmTranslationService if settings.translation_reuse_worker
                        else IsolatedTranslationService)
    translation = translation_type(settings.translation_model_path, settings.translation_timeout_seconds)
    application.state.transcription_service = service
    application.state.translation_service = translation
    preview = PreviewRuntime(settings) if settings.enable_live_preview else None
    application.state.preview_runtime = preview
    if preview is not None and settings.enable_shared_asr_lane:
        service.native_admission = preview.formal_asr_admission
    online = (OnlineProcess(settings.online_asr_manifest_path, settings.online_asr_manifest_sha256)
              if settings.online_asr_manifest_path is not None else None)
    application.state.online_asr_service = online
    try:
        if settings.enable_pipeline_startup_warmup:
            await anyio.to_thread.run_sync(service.warmup)
            await anyio.to_thread.run_sync(translation.translate, 'Hello.')
            if preview is not None:
                await anyio.to_thread.run_sync(partial(preview.warmup, native=True))
        elif preview is not None and settings.enable_preview_startup_warmup:
            await anyio.to_thread.run_sync(preview.warmup)
        yield
    finally:
        try:
            with anyio.CancelScope(shield=True):
                try:
                    try:
                        if online is not None:
                            await anyio.to_thread.run_sync(online.close)
                    finally:
                        if preview is not None:
                            await anyio.to_thread.run_sync(preview.close)
                finally:
                    try:
                        await anyio.to_thread.run_sync(translation.close)
                    finally:
                        await anyio.to_thread.run_sync(service.close)
        finally:
            application.state.transcription_service = None
            application.state.translation_service = None
            application.state.preview_runtime = None
            application.state.online_asr_service = None


app = FastAPI(
    lifespan=lifespan,
    title=settings.app_name,
    version=__version__,
    description="Context-first AI lecture copilot API",
)
app.add_middleware(CaptionProgressCompression, prefix=settings.api_prefix)
app.add_middleware(NetworkWorkspace)

app.include_router(health_router, prefix=settings.api_prefix)
app.include_router(ingestion_router, prefix=settings.api_prefix)
app.include_router(context_router, prefix=settings.api_prefix)
app.include_router(courses_router, prefix=settings.api_prefix)
app.include_router(transcription_router, prefix=settings.api_prefix)
app.include_router(preview_router, prefix=settings.api_prefix)
app.include_router(online_asr_router, prefix=settings.api_prefix)
app.include_router(translation_router, prefix=settings.api_prefix)
app.include_router(notes_router, prefix=settings.api_prefix)
app.include_router(sessions_router, prefix=settings.api_prefix)
app.include_router(capture_router, prefix=settings.api_prefix)
app.include_router(summaries_router, prefix=settings.api_prefix)
app.include_router(ui_router)
app.mount("/assets", StaticFiles(directory=WEB_DIRECTORY), name="assets")

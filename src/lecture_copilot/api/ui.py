from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

from lecture_copilot.config import settings
from lecture_copilot.setup_checks import ASR_MODEL_FILES, asr_setup, build_report, model_issues
from lecture_copilot.summaries.provider import summary_available
from lecture_copilot.translation.service import translation_available

router = APIRouter(include_in_schema=False)
WEB_DIRECTORY = Path(__file__).resolve().parents[1] / "web"


@router.get("/")
def workspace() -> FileResponse:
    return FileResponse(
        WEB_DIRECTORY / "index.html",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "microphone=(self), camera=(), display-capture=()",
        },
    )


@router.get("/ui/config")
def workspace_config() -> dict:
    asr_available = asr_setup(settings).available
    preview_available = (settings.enable_live_preview and asr_available
        and (settings.preview_asr_model_path is None
             or not model_issues(settings.preview_asr_model_path, ASR_MODEL_FILES)))
    return {
        "network_mode": settings.network_origin is not None,
        "caption_progress_available": True,
        "preview_available": preview_available,
        "preview_delta_available": preview_available,
        "preview_busy_recovery_available": settings.enable_preview_busy_recovery
            and preview_available,
        "preview_url": f"{settings.api_prefix}/audio/preview",
        "captures_url": f"{settings.api_prefix}/captures",
        "summary_available": summary_available(settings.summary_endpoint, settings.summary_model_name),
        "summary_timeout_seconds": settings.summary_timeout_seconds,
        "sessions_url": f"{settings.api_prefix}/sessions",
        "notes_url": f"{settings.api_prefix}/notes/extract",
        "translate_url": f"{settings.api_prefix}/translation/translate",
        "translation_available": translation_available(settings.translation_model_path),
        "translation_timeout_seconds": settings.translation_timeout_seconds,
        "transcribe_url": f"{settings.api_prefix}/audio/transcribe",
        "asr_available": asr_available,
        "asr_timeout_seconds": settings.asr_timeout_seconds,
        "parse_url": f"{settings.api_prefix}/ingestion/parse",
        "courses_url": f"{settings.api_prefix}/courses",
        "context_url": f"{settings.api_prefix}/context/build",
        "max_files": settings.parse_max_files,
        "max_file_bytes": settings.parse_max_upload_mb * 1024 * 1024,
        "parse_timeout_seconds": settings.parse_timeout_seconds,
    }


@router.get("/ui/setup")
def workspace_setup() -> JSONResponse:
    return JSONResponse(build_report(settings).model_dump(mode='json'),
                        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

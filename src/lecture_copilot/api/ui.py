from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from lecture_copilot.config import settings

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
    return {
        "parse_url": f"{settings.api_prefix}/ingestion/parse",
        "courses_url": f"{settings.api_prefix}/courses",
        "context_url": f"{settings.api_prefix}/context/build",
        "max_files": settings.parse_max_files,
        "max_file_bytes": settings.parse_max_upload_mb * 1024 * 1024,
        "parse_timeout_seconds": settings.parse_timeout_seconds,
    }

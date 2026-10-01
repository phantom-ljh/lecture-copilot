from __future__ import annotations

from typing import Annotated

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from lecture_copilot.config import settings
from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument
from lecture_copilot.ingestion.parser import DocumentParsingError
from lecture_copilot.ingestion.service import IsolatedParsingService
from lecture_copilot.ingestion.upload import (
    UploadValidationError,
    inspect_upload,
    validate_office_archive,
)

router = APIRouter(prefix="/ingestion", tags=["ingestion"])
parse_limiter = CapacityLimiter(2)


class RejectedUpload(BaseModel):
    filename: str | None
    reason: str


class UploadInspectionResponse(BaseModel):
    accepted: list[SourceDocument]
    rejected: list[RejectedUpload]


class ParseRejection(RejectedUpload):
    code: str


class ParsingResponse(BaseModel):
    parsed: list[ParsedDocument]
    rejected: list[ParseRejection]


def get_parsing_service() -> IsolatedParsingService:
    return IsolatedParsingService(
        max_pages=settings.parse_max_pages,
        timeout_seconds=settings.parse_timeout_seconds,
    )


@router.post("/parse", response_model=ParsingResponse)
async def parse_course_files(
    files: Annotated[list[UploadFile], File(description="Course files to parse")],
    service: Annotated[IsolatedParsingService, Depends(get_parsing_service)],
) -> ParsingResponse:
    if len(files) > settings.parse_max_files:
        raise HTTPException(status_code=413, detail="Too many files in one parsing request")
    parsed: list[ParsedDocument] = []
    rejected: list[ParseRejection] = []
    for upload in files:
        try:
            source = await inspect_upload(upload, settings.parse_max_upload_mb * 1024 * 1024)
            content = await upload.read()
            await upload.seek(0)
            validate_office_archive(source.source_format, content)
            parsed.append(
                await to_thread.run_sync(service.parse, source, content, limiter=parse_limiter)
            )
        except UploadValidationError as exc:
            rejected.append(
                ParseRejection(
                    filename=upload.filename,
                    code="invalid_file",
                    reason=str(exc),
                )
            )
        except DocumentParsingError as exc:
            rejected.append(
                ParseRejection(
                    filename=upload.filename,
                    code=exc.code,
                    reason=str(exc),
                )
            )
    return ParsingResponse(parsed=parsed, rejected=rejected)


@router.post("/inspect", response_model=UploadInspectionResponse)
async def inspect_course_files(
    files: Annotated[
        list[UploadFile], File(description="Course files to validate before ingestion")
    ],
) -> UploadInspectionResponse:
    accepted: list[SourceDocument] = []
    rejected: list[RejectedUpload] = []

    for upload in files:
        try:
            accepted.append(await inspect_upload(upload, settings.max_upload_bytes))
        except UploadValidationError as exc:
            rejected.append(RejectedUpload(filename=upload.filename, reason=str(exc)))

    return UploadInspectionResponse(accepted=accepted, rejected=rejected)

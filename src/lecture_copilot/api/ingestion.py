from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, UploadFile
from pydantic import BaseModel

from lecture_copilot.config import settings
from lecture_copilot.ingestion.models import SourceDocument
from lecture_copilot.ingestion.upload import UploadValidationError, inspect_upload

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


class RejectedUpload(BaseModel):
    filename: str | None
    reason: str


class UploadInspectionResponse(BaseModel):
    accepted: list[SourceDocument]
    rejected: list[RejectedUpload]


@router.post("/inspect", response_model=UploadInspectionResponse)
async def inspect_course_files(
    files: Annotated[list[UploadFile], File(description="Course files to validate before ingestion")],
) -> UploadInspectionResponse:
    accepted: list[SourceDocument] = []
    rejected: list[RejectedUpload] = []

    for upload in files:
        try:
            accepted.append(await inspect_upload(upload, settings.max_upload_bytes))
        except UploadValidationError as exc:
            rejected.append(RejectedUpload(filename=upload.filename, reason=str(exc)))

    return UploadInspectionResponse(accepted=accepted, rejected=rejected)

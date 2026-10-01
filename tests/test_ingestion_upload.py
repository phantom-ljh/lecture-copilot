from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from lecture_copilot.ingestion.models import SourceFormat
from lecture_copilot.ingestion.upload import (
    UploadValidationError,
    inspect_upload,
    normalize_filename,
)


def make_upload(filename: str, content: bytes, media_type: str) -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": media_type}),
    )


@pytest.mark.asyncio
async def test_inspect_valid_pdf_and_reset_stream() -> None:
    upload = make_upload("lecture.pdf", b"%PDF-1.7\nmock content", "application/pdf")

    source = await inspect_upload(upload, max_bytes=1024)

    assert source.filename == "lecture.pdf"
    assert source.source_format is SourceFormat.PDF
    assert source.size_bytes == 21
    assert await upload.read(5) == b"%PDF-"


@pytest.mark.asyncio
async def test_rejects_fake_office_container() -> None:
    upload = make_upload(
        "lecture.pptx",
        b"this is not a zip container",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )

    with pytest.raises(UploadValidationError, match="Office ZIP container"):
        await inspect_upload(upload, max_bytes=1024)


@pytest.mark.asyncio
async def test_rejects_file_over_limit_and_resets_stream() -> None:
    upload = make_upload("large.pdf", b"%PDF-1.7\n" + b"x" * 30, "application/pdf")

    with pytest.raises(UploadValidationError, match="file exceeds"):
        await inspect_upload(upload, max_bytes=10)

    assert await upload.read(5) == b"%PDF-"


def test_rejects_path_filename() -> None:
    with pytest.raises(UploadValidationError, match="must not contain a path"):
        normalize_filename("../lecture.pdf")

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from fastapi import UploadFile

from lecture_copilot.ingestion.models import SourceDocument, SourceFormat

CHUNK_SIZE = 1024 * 1024

FORMAT_BY_EXTENSION = {
    ".pdf": SourceFormat.PDF,
    ".pptx": SourceFormat.PPTX,
    ".docx": SourceFormat.DOCX,
    ".xlsx": SourceFormat.XLSX,
}

DEFAULT_MEDIA_TYPES = {
    SourceFormat.PDF: "application/pdf",
    SourceFormat.PPTX: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    SourceFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    SourceFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


class UploadValidationError(ValueError):
    pass


def validate_office_archive(
    source_format: SourceFormat,
    content: bytes,
    max_expanded_bytes: int = 100 * 1024 * 1024,
    max_members: int = 10000,
) -> None:
    """Check format and declared expansion before Office parsing, without extracting files."""
    if source_format is SourceFormat.PDF:
        return
    required_part = {
        SourceFormat.DOCX: "word/document.xml",
        SourceFormat.PPTX: "ppt/presentation.xml",
        SourceFormat.XLSX: "xl/workbook.xml",
    }[source_format]
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > max_members or sum(m.file_size for m in members) > max_expanded_bytes:
                raise UploadValidationError("Office archive exceeds the expansion limit")
            if any(m.flag_bits & 1 for m in members):
                raise UploadValidationError("Encrypted Office archives are not supported")
            if not {"[Content_Types].xml", required_part}.issubset(archive.namelist()):
                raise UploadValidationError("Office archive does not match the file extension")
    except BadZipFile as exc:
        raise UploadValidationError("Office archive is invalid") from exc


def normalize_filename(filename: str | None) -> str:
    if not filename:
        raise UploadValidationError("file must have a filename")

    if "/" in filename or "\\" in filename:
        raise UploadValidationError("filename must not contain a path")

    safe_name = Path(filename).name
    if safe_name != filename or safe_name in {".", ".."}:
        raise UploadValidationError("filename must not contain a path")

    return safe_name


def validate_signature(source_format: SourceFormat, header: bytes) -> None:
    if source_format is SourceFormat.PDF:
        if b"%PDF-" not in header[:1024]:
            raise UploadValidationError("file extension is .pdf but PDF header was not detected")
        return

    if not header.startswith(ZIP_SIGNATURES):
        raise UploadValidationError(
            f"file extension is .{source_format.value} but an Office ZIP container was not detected"
        )


async def inspect_upload(upload: UploadFile, max_bytes: int) -> SourceDocument:
    filename = normalize_filename(upload.filename)
    extension = Path(filename).suffix.lower()

    try:
        source_format = FORMAT_BY_EXTENSION[extension]
    except KeyError as exc:
        supported = ", ".join(sorted(FORMAT_BY_EXTENSION))
        raise UploadValidationError(
            f"unsupported file type; supported extensions: {supported}"
        ) from exc

    digest = sha256()
    size_bytes = 0
    header = b""

    while chunk := await upload.read(CHUNK_SIZE):
        if not header:
            header = chunk[:1024]

        size_bytes += len(chunk)
        if size_bytes > max_bytes:
            await upload.seek(0)
            raise UploadValidationError(f"file exceeds the {max_bytes // (1024 * 1024)} MB limit")

        digest.update(chunk)

    await upload.seek(0)

    if size_bytes == 0:
        raise UploadValidationError("file is empty")

    validate_signature(source_format, header)

    return SourceDocument(
        filename=filename,
        source_format=source_format,
        media_type=upload.content_type or DEFAULT_MEDIA_TYPES[source_format],
        size_bytes=size_bytes,
        sha256=digest.hexdigest(),
    )

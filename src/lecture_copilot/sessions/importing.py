"""Bounded, strict parsing of exported archives; imports create new copies."""

import json
from uuid import UUID

from lecture_copilot.sessions.models import SavedSession, SaveSession

MAX_IMPORT_BYTES = 12 * 1024 * 1024


class ImportTooLarge(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("nonfinite JSON number")


def reject_unknown_fields(original, canonical):
    # Existing domain models may ignore extras. An imported backup must not silently
    # discard fields from a newer schema or hide unverified content in an export.
    if isinstance(original, dict) and isinstance(canonical, dict):
        if original.keys() - canonical.keys():
            raise ValueError("unknown archive field")
        for key in original:
            reject_unknown_fields(original[key], canonical[key])
    elif isinstance(original, list) and isinstance(canonical, list):
        for before, after in zip(original, canonical):
            reject_unknown_fields(before, after)


def parse_import(data: bytes, session_id: UUID, omit_course_links: bool = False) -> SaveSession:
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportTooLarge
    try:
        raw = json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        archive = SavedSession.model_validate(raw)
        reject_unknown_fields(raw, archive.model_dump(mode="json"))
        if archive.session_id == session_id:
            raise ValueError("import requires a new identifier")
        if (
            archive.created_at.utcoffset() is None
            or archive.updated_at.utcoffset() is None
            or archive.updated_at < archive.created_at
        ):
            raise ValueError("invalid archive chronology")
        if omit_course_links and archive.bundle.notes:
            archive.bundle.notes.course_links = None
        return SaveSession(session_id=session_id, title=archive.title, bundle=archive.bundle)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("invalid exported classroom archive") from exc

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from lecture_copilot.api.courses import Repository, current_course
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.notes.course_links import link_course
from lecture_copilot.notes.models import NotesRequest, NotesResult
from lecture_copilot.notes.service import ExtractiveNotesService, NotesExtractor, validate_notes

router = APIRouter(prefix="/notes", tags=["notes"], route_class=PrivateRoute)


def get_notes_service() -> NotesExtractor:
    return ExtractiveNotesService()


@router.post("/extract", response_model=NotesResult)
def extract_notes(
    request: NotesRequest,
    service: Annotated[NotesExtractor, Depends(get_notes_service)],
    repository: Repository,
) -> NotesResult:
    reference = request.model_copy(deep=True)
    try:
        output = service.extract(request)
        if not isinstance(output, NotesResult):
            raise TypeError("invalid notes result")
        result = NotesResult.model_validate(output.model_dump())
        if result.course_links is not None:
            raise ValueError("extractor cannot supply course evidence")
        validate_notes(result, reference)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            502, "notes failed source verification; transcript is unchanged"
        ) from exc
    if reference.link_course:
        binding = reference.transcript.course
        course = current_course(binding.course_id, binding.course_version, repository)
        if (
            binding.content_fingerprint != course.original_pack.content_fingerprint
            or binding.course_name != course.original_pack.course_name
        ):
            raise HTTPException(409, "captured course identity differs; reopen and record again")
        try:
            result.course_links = link_course(result, course)
            if (
                len(json.dumps(result.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
                > 2 * 1024 * 1024
            ):
                raise ValueError("linked output budget exceeded")
        except ValueError as exc:
            raise HTTPException(
                413, "course linkage budget exceeded; retry without course links"
            ) from exc
    return result

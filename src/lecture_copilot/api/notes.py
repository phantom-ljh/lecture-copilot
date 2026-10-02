from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.notes.models import NotesRequest, NotesResult
from lecture_copilot.notes.service import ExtractiveNotesService, NotesExtractor, validate_notes

router = APIRouter(prefix="/notes", tags=["notes"], route_class=PrivateRoute)


def get_notes_service() -> NotesExtractor:
    return ExtractiveNotesService()


@router.post("/extract", response_model=NotesResult)
def extract_notes(
    request: NotesRequest, service: Annotated[NotesExtractor, Depends(get_notes_service)]
) -> NotesResult:
    reference = request.model_copy(deep=True)
    try:
        output = service.extract(request)
        if not isinstance(output, NotesResult):
            raise TypeError("invalid notes result")
        result = NotesResult.model_validate(output.model_dump())
        validate_notes(result, reference)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            502, "notes failed source verification; transcript is unchanged"
        ) from exc
    return result

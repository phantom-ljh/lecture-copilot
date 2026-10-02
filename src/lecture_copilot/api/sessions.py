import sqlite3
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from lecture_copilot.api.courses import Repository as CourseRepository
from lecture_copilot.api.courses import current_course
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.config import settings
from lecture_copilot.notes.course_links import link_course
from lecture_copilot.sessions.models import RenameSession, SavedSession, SaveSession, SessionPage
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
    SQLiteSessionRepository,
)

router = APIRouter(prefix="/sessions", tags=["sessions"], route_class=PrivateRoute)


def get_session_repository():
    return SQLiteSessionRepository(settings.session_database_path)


Repository = Annotated[SQLiteSessionRepository, Depends(get_session_repository)]


def storage(operation: Callable):
    try:
        return operation()
    except SessionNotFound as exc:
        raise HTTPException(404, "session not found") from exc
    except SessionConflict as exc:
        raise HTTPException(
            409, "session changed or identifier already used; reload before retrying"
        ) from exc
    except SessionQuota as exc:
        raise HTTPException(413, "local archive storage limit reached") from exc
    except SessionCorrupt as exc:
        raise HTTPException(500, "saved session failed integrity validation") from exc
    except (sqlite3.DatabaseError, OSError) as exc:
        raise HTTPException(503, "local archive storage unavailable") from exc
    except ValueError as exc:
        raise HTTPException(422, "session failed source validation") from exc


@router.post("", response_model=SavedSession)
def save_session(request: SaveSession, repository: Repository, courses: CourseRepository):
    def verify(bundle):
        if bundle.notes and bundle.notes.course_links:
            binding = bundle.source_transcript.course
            course = current_course(binding.course_id, binding.course_version, courses)
            if bundle.notes.course_links != link_course(bundle.notes, course):
                raise ValueError("course evidence mismatch")

    return storage(lambda: repository.save(request, verify))


@router.get("", response_model=SessionPage)
def list_sessions(
    repository: Repository,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return storage(lambda: repository.list(q, limit, offset))


@router.get("/{session_id}", response_model=SavedSession)
def load_session(session_id: UUID, repository: Repository):
    return storage(lambda: repository.load(session_id))


@router.patch("/{session_id}", response_model=SavedSession)
def rename_session(session_id: UUID, request: RenameSession, repository: Repository):
    return storage(lambda: repository.change(session_id, request.expected_version, request))


@router.delete("/{session_id}", status_code=204)
def delete_session(
    session_id: UUID,
    repository: Repository,
    expected_version: Annotated[int, Query(ge=1)],
):
    storage(lambda: repository.change(session_id, expected_version))
    return Response(status_code=204)

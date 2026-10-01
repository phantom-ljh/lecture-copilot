from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from lecture_copilot.config import settings
from lecture_copilot.context.models import CourseContextPack
from lecture_copilot.courses.models import CourseSummary, ReviewRequest, SavedCourse
from lecture_copilot.courses.repository import (
    CourseConflict,
    CourseNotFound,
    SQLiteCourseRepository,
)
from lecture_copilot.retrieval.models import PhraseHintsResponse, SearchRequest, SearchResponse
from lecture_copilot.retrieval.service import CourseRetriever, LexicalCourseRetriever


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/courses", tags=["courses"], dependencies=[Depends(private_response)])


def get_course_repository() -> SQLiteCourseRepository:
    return SQLiteCourseRepository(settings.course_database_path)


Repository = Annotated[SQLiteCourseRepository, Depends(get_course_repository)]


@router.post("", response_model=SavedCourse)
def save_course(pack: CourseContextPack, repository: Repository) -> SavedCourse:
    try:
        return repository.save(pack)
    except CourseConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("", response_model=list[CourseSummary])
def list_courses(
    repository: Repository,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CourseSummary]:
    return repository.list(limit, offset)


@router.get("/{course_id}", response_model=SavedCourse)
def load_course(course_id: UUID, repository: Repository) -> SavedCourse:
    try:
        return repository.load(course_id)
    except CourseNotFound as exc:
        raise HTTPException(404, "course not found") from exc


@router.patch("/{course_id}/reviews", response_model=SavedCourse)
def review_course(
    course_id: UUID,
    request: ReviewRequest,
    repository: Repository,
) -> SavedCourse:
    try:
        return repository.review(course_id, request)
    except CourseNotFound as exc:
        raise HTTPException(404, "course not found") from exc
    except CourseConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def get_course_retriever() -> CourseRetriever:
    return LexicalCourseRetriever()


Retriever = Annotated[CourseRetriever, Depends(get_course_retriever)]


def current_course(
    course_id: UUID, version: int, repository: SQLiteCourseRepository
) -> SavedCourse:
    try:
        course = repository.load(course_id)
    except CourseNotFound as exc:
        raise HTTPException(404, "course not found") from exc
    if course.version != version:
        raise HTTPException(409, "course changed; reopen before retrieval")
    return course


@router.post("/{course_id}/search", response_model=SearchResponse)
def search_course(
    course_id: UUID,
    request: SearchRequest,
    repository: Repository,
    retriever: Retriever,
) -> SearchResponse:
    course = current_course(course_id, request.expected_version, repository)
    try:
        return retriever.search(course, request)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{course_id}/phrases", response_model=PhraseHintsResponse)
def course_phrases(
    course_id: UUID,
    expected_version: Annotated[int, Query(ge=1)],
    repository: Repository,
    retriever: Retriever,
) -> PhraseHintsResponse:
    return retriever.phrases(current_course(course_id, expected_version, repository))

from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from lecture_copilot.context.builder import (
    ContextBuilder,
    ContextBuildError,
    RuleBasedContextBuilder,
)
from lecture_copilot.context.models import CourseContextPack
from lecture_copilot.ingestion.models import ParsedDocument
from lecture_copilot.models import Course

router = APIRouter(prefix="/context", tags=["context"])


class ContextBuildRequest(BaseModel):
    course: Course
    documents: list[ParsedDocument] = Field(min_length=1, max_length=20)


def get_context_builder() -> ContextBuilder:
    return RuleBasedContextBuilder()


@router.post("/build", response_model=CourseContextPack)
async def build_context(
    request: ContextBuildRequest,
    builder: Annotated[ContextBuilder, Depends(get_context_builder)],
) -> CourseContextPack:
    try:
        return await to_thread.run_sync(builder.build, request.course, request.documents)
    except ContextBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

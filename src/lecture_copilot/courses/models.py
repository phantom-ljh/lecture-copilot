from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lecture_copilot.context.models import CourseContextPack


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    category: Literal["glossary", "acronyms"]
    item_index: int = Field(ge=0)
    label: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2000)

    @field_validator("label", "value")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("review text cannot be blank")
        return value


class ReviewEvent(BaseModel):
    version: int
    category: Literal["glossary", "acronyms"]
    item_index: int
    label: str
    value: str
    confirmed_at: datetime


class SavedCourse(BaseModel):
    original_pack: CourseContextPack
    version: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime
    history: list[ReviewEvent] = Field(default_factory=list)


class CourseSummary(BaseModel):
    course_id: UUID
    course_name: str
    version: int
    updated_at: datetime

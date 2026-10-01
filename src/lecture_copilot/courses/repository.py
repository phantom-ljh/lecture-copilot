"""SQLite transactions preserve originals and serialize review revisions."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from lecture_copilot.context.models import CourseContextPack
from lecture_copilot.courses.models import CourseSummary, ReviewEvent, ReviewRequest, SavedCourse

MAX_RECORD_BYTES = 8 * 1024 * 1024


def serialize_record(record: SavedCourse) -> str:
    serialized = record.model_dump_json()
    if len(serialized.encode("utf-8")) > MAX_RECORD_BYTES:
        raise ValueError("saved course exceeds storage limit")
    return serialized


class CourseNotFound(Exception):
    pass


class CourseConflict(Exception):
    pass


class SQLiteCourseRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        self.path.chmod(0o600)
        connection.execute("""CREATE TABLE IF NOT EXISTS courses (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL,
            version INTEGER NOT NULL, record TEXT NOT NULL)""")
        return connection

    def save(self, pack: CourseContextPack) -> SavedCourse:
        now = datetime.now(UTC)
        record = SavedCourse(original_pack=pack, version=1, created_at=now, updated_at=now)
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT record FROM courses WHERE id = ?", (str(pack.course_id),)
                ).fetchone()
                if row:
                    existing = SavedCourse.model_validate_json(row[0])
                    if existing.original_pack != pack:
                        raise CourseConflict("course ID already contains a different original pack")
                    return existing  # Safe retry after a lost response, including existing reviews.
                connection.execute(
                    "INSERT INTO courses VALUES (?, ?, ?, ?, ?)",
                    (
                        str(pack.course_id),
                        pack.course_name,
                        now.isoformat(),
                        record.version,
                        serialize_record(record),
                    ),
                )
            return record
        finally:
            connection.close()

    def load(self, course_id: UUID) -> SavedCourse:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT record FROM courses WHERE id = ?", (str(course_id),)
            ).fetchone()
            if not row:
                raise CourseNotFound
            return SavedCourse.model_validate_json(row[0])
        finally:
            connection.close()

    def list(self, limit: int, offset: int) -> list[CourseSummary]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT id, name, updated_at, version FROM courses "
                "ORDER BY updated_at DESC, id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [
                CourseSummary(
                    course_id=row[0],
                    course_name=row[1],
                    updated_at=row[2],
                    version=row[3],
                )
                for row in rows
            ]
        finally:
            connection.close()

    def review(self, course_id: UUID, request: ReviewRequest) -> SavedCourse:
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT record FROM courses WHERE id = ?", (str(course_id),)
                ).fetchone()
                if not row:
                    raise CourseNotFound
                record = SavedCourse.model_validate_json(row[0])
                if record.version != request.expected_version:
                    raise CourseConflict("course changed; reload before reviewing")
                if request.item_index >= len(getattr(record.original_pack, request.category)):
                    raise ValueError("candidate index is out of range")
                record.version += 1
                record.updated_at = datetime.now(UTC)
                record.history.append(
                    ReviewEvent(
                        version=record.version,
                        category=request.category,
                        item_index=request.item_index,
                        label=request.label,
                        value=request.value,
                        confirmed_at=record.updated_at,
                    )
                )
                connection.execute(
                    "UPDATE courses SET updated_at = ?, version = ?, record = ? WHERE id = ?",
                    (
                        record.updated_at.isoformat(),
                        record.version,
                        serialize_record(record),
                        str(course_id),
                    ),
                )
            return record
        finally:
            connection.close()

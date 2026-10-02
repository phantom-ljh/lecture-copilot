"""Immutable bundles, transactional quotas and optimistic metadata changes."""

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from lecture_copilot.sessions.models import (
    RenameSession,
    SavedSession,
    SaveSession,
    SessionPage,
    SessionSummary,
    encoded,
)

MAX_SESSIONS = 1000
MAX_STORAGE_BYTES = 128 * 1024 * 1024


class SessionNotFound(Exception):
    pass


class SessionConflict(Exception):
    pass


class SessionQuota(Exception):
    pass


class SessionCorrupt(Exception):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SQLiteSessionRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        self.path.chmod(0o600)
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("""CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, version INTEGER NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, course_name TEXT,
            duration REAL NOT NULL, has_translation INTEGER NOT NULL, has_notes INTEGER NOT NULL,
            request_sha TEXT NOT NULL, record BLOB NOT NULL, record_sha TEXT NOT NULL,
            size_bytes INTEGER NOT NULL)""")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS session_recent ON sessions(updated_at DESC, id)"
        )
        connection.execute("CREATE TABLE IF NOT EXISTS session_tombstones (id TEXT PRIMARY KEY)")
        return connection

    @staticmethod
    def _decode(row, expected_id: UUID):
        if row is None:
            raise SessionNotFound
        try:
            data, checksum = row
            if digest(data) != checksum:
                raise ValueError("checksum")
            record = SavedSession.model_validate_json(data)
            if record.session_id != expected_id:
                raise ValueError("record identity")
            return record
        except (TypeError, ValueError) as exc:
            raise SessionCorrupt from exc

    def load(self, session_id: UUID):
        connection = self._connect()
        try:
            return self._decode(
                connection.execute(
                    "SELECT record, record_sha FROM sessions WHERE id=?", (str(session_id),)
                ).fetchone(),
                session_id,
            )
        finally:
            connection.close()

    def save(self, request: SaveSession, verify_new=lambda bundle: None):
        # Revalidate mutable model instances before storage.
        request = SaveSession.model_validate_json(encoded(request))
        fingerprint = digest(encoded(request))
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT record, record_sha, request_sha FROM sessions WHERE id=?",
                    (str(request.session_id),),
                ).fetchone()
                if row:
                    if row[2] != fingerprint:
                        raise SessionConflict
                    return self._decode(row[:2], request.session_id)
                if connection.execute(
                    "SELECT 1 FROM session_tombstones WHERE id=?", (str(request.session_id),)
                ).fetchone():
                    raise SessionConflict
                verify_new(request.bundle)
                now = datetime.now(UTC)
                record = SavedSession(
                    **request.model_dump(), version=1, created_at=now, updated_at=now
                )
                data = encoded(record)
                count, size = connection.execute(
                    "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM sessions"
                ).fetchone()
                if count >= MAX_SESSIONS or size + len(data) > MAX_STORAGE_BYTES:
                    raise SessionQuota
                source = record.bundle.source_transcript
                connection.execute(
                    "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(record.session_id),
                        record.title,
                        1,
                        now.isoformat(),
                        now.isoformat(),
                        source.course.course_name if source.course else None,
                        source.duration_seconds,
                        record.bundle.translation is not None,
                        record.bundle.notes is not None,
                        fingerprint,
                        data,
                        digest(data),
                        len(data),
                    ),
                )
                return record
        finally:
            connection.close()

    def list(self, query: str, limit: int, offset: int):
        connection = self._connect()
        try:
            # Literal substring matching: %, _, quotes and backslashes are not SQL patterns.
            where = "WHERE instr(lower(title), lower(?)) > 0 OR instr(lower(COALESCE(course_name,'')), lower(?)) > 0"
            with connection:
                connection.execute("BEGIN")
                total = connection.execute(
                    f"SELECT COUNT(*) FROM sessions {where}", (query, query)
                ).fetchone()[0]
                rows = connection.execute(
                    f"SELECT id,title,version,created_at,updated_at,course_name,duration,has_translation,has_notes FROM sessions {where} ORDER BY updated_at DESC,id LIMIT ? OFFSET ?",
                    (query, query, limit, offset),
                ).fetchall()
            return SessionPage(
                items=[
                    SessionSummary(
                        session_id=r[0],
                        title=r[1],
                        version=r[2],
                        created_at=r[3],
                        updated_at=r[4],
                        course_name=r[5],
                        duration_seconds=r[6],
                        has_translation=bool(r[7]),
                        has_notes=bool(r[8]),
                    )
                    for r in rows
                ],
                total=total,
                limit=limit,
                offset=offset,
            )
        finally:
            connection.close()

    def change(self, session_id: UUID, expected_version: int, rename: RenameSession | None = None):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                record = self._decode(
                    connection.execute(
                        "SELECT record, record_sha FROM sessions WHERE id=?", (str(session_id),)
                    ).fetchone(),
                    session_id,
                )
                if record.version != expected_version:
                    raise SessionConflict
                if rename is None:
                    connection.execute(
                        "INSERT INTO session_tombstones VALUES (?)", (str(session_id),)
                    )
                    connection.execute("DELETE FROM sessions WHERE id=?", (str(session_id),))
                    return None
                record.title = rename.title
                record.version += 1
                record.updated_at = datetime.now(UTC)
                record = SavedSession.model_validate_json(encoded(record))
                data = encoded(record)
                size = connection.execute("SELECT SUM(size_bytes) FROM sessions").fetchone()[0]
                old_size = connection.execute(
                    "SELECT size_bytes FROM sessions WHERE id=?", (str(session_id),)
                ).fetchone()[0]
                if size - old_size + len(data) > MAX_STORAGE_BYTES:
                    raise SessionQuota
                connection.execute(
                    "UPDATE sessions SET title=?,version=?,updated_at=?,record=?,record_sha=?,size_bytes=? WHERE id=?",
                    (
                        record.title,
                        record.version,
                        record.updated_at.isoformat(),
                        data,
                        digest(data),
                        len(data),
                        str(session_id),
                    ),
                )
                return record
        finally:
            connection.close()

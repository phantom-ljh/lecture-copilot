"""Serialized append/close/delete, byte-identical retries and bounded PCM WAV storage."""

import hashlib
import sqlite3
import struct
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.capture.bilingual_search import BilingualSearchStore
from lecture_copilot.capture.decoding import DecodingStore
from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.live import can_decode_open
from lecture_copilot.capture.live_store import LiveStore
from lecture_copilot.capture.models import (
    MAX_CHUNK_BYTES,
    MAX_SAMPLES,
    RATE,
    CaptureChunk,
    CaptureDetail,
    CaptureSummary,
    CloseCapture,
    CreateCapture,
)
from lecture_copilot.capture.notes_store import NotesStore
from lecture_copilot.capture.overview import OverviewStore
from lecture_copilot.capture.search import SearchStore
from lecture_copilot.capture.summary_store import SummaryStore
from lecture_copilot.capture.transcripts import (
    MAX_RESULT_BYTES,
    MAX_TRANSCRIPT_STORAGE_BYTES,
    ChunkTranscript,
    Language,
    TranscriptIndex,
    TranscriptStatus,
    validate_result,
)
from lecture_copilot.capture.translation_store import TranslationStore
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)

MAX_CAPTURE_BYTES = 512 * 1024 * 1024
MAX_CAPTURES = 1000


def wav_samples(data: bytes) -> int:
    """Accept only the canonical PCM header our worklet emits; no opaque codec fragments."""
    if not 44 < len(data) <= MAX_CHUNK_BYTES or len(data) % 2:
        raise ValueError("WAV size")
    expected = struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", len(data) - 8, b"WAVE", b"fmt ", 16,
        1, 1, RATE, RATE * 2, 2, 16, b"data", len(data) - 44,
    )
    if data[:44] != expected:
        raise ValueError("WAV format")
    return (len(data) - 44) // 2


class SQLiteCaptureRepository(LiveStore, SummaryStore, DecodingStore, OverviewStore, BilingualSearchStore, TranslationStore, NotesStore, SearchStore):
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        self.path.chmod(0o600)
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("""CREATE TABLE IF NOT EXISTS captures (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, state TEXT NOT NULL,
            created_at TEXT NOT NULL, ended_at TEXT)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS capture_chunks (
            capture_id TEXT NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL, start_sample INTEGER NOT NULL, sample_count INTEGER NOT NULL,
            sha256 TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(capture_id, sequence))""")
        connection.execute("CREATE TABLE IF NOT EXISTS capture_tombstones (id TEXT PRIMARY KEY)")
        connection.execute('''CREATE TABLE IF NOT EXISTS capture_live (
            capture_id TEXT PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE,
            data BLOB NOT NULL, sha256 TEXT NOT NULL)''')
        connection.execute('''CREATE TABLE IF NOT EXISTS capture_summaries (
            capture_id TEXT NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
            end_sequence INTEGER NOT NULL, language TEXT NOT NULL, created_at TEXT NOT NULL,
            sha256 TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(capture_id,end_sequence,language))''')
        connection.execute("""CREATE TABLE IF NOT EXISTS capture_decoding (
            capture_id TEXT PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE,
            data BLOB NOT NULL, sha256 TEXT NOT NULL)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS capture_transcripts (
            capture_id TEXT NOT NULL, sequence INTEGER NOT NULL, language TEXT NOT NULL,
            created_at TEXT NOT NULL, data BLOB NOT NULL, result_sha256 TEXT NOT NULL,
            PRIMARY KEY(capture_id,sequence,language),
            FOREIGN KEY(capture_id,sequence) REFERENCES capture_chunks(capture_id,sequence)
                ON DELETE CASCADE)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS capture_translations (
            capture_id TEXT NOT NULL, sequence INTEGER NOT NULL, language TEXT NOT NULL,
            created_at TEXT NOT NULL, source_sha256 TEXT NOT NULL, result_sha256 TEXT NOT NULL,
            data BLOB NOT NULL, PRIMARY KEY(capture_id,sequence,language),
            FOREIGN KEY(capture_id,sequence,language)
                REFERENCES capture_transcripts(capture_id,sequence,language) ON DELETE CASCADE)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS capture_notes (
            capture_id TEXT NOT NULL, sequence INTEGER NOT NULL, language TEXT NOT NULL,
            created_at TEXT NOT NULL, source_sha256 TEXT NOT NULL, result_sha256 TEXT NOT NULL,
            data BLOB NOT NULL, PRIMARY KEY(capture_id,sequence,language),
            FOREIGN KEY(capture_id,sequence,language)
                REFERENCES capture_transcripts(capture_id,sequence,language) ON DELETE CASCADE)""")
        connection.execute("CREATE INDEX IF NOT EXISTS capture_transcripts_language_sequence "
                           "ON capture_transcripts(capture_id,language,sequence)")
        return connection

    @staticmethod
    def _detail(connection, capture_id):
        row = connection.execute(
            "SELECT title,state,created_at,ended_at FROM captures WHERE id=?", (str(capture_id),)
        ).fetchone()
        if row is None:
            raise SessionNotFound
        rows = connection.execute(
            "SELECT sequence,start_sample,sample_count,length(data),sha256 FROM capture_chunks "
            "WHERE capture_id=? ORDER BY sequence LIMIT ?", (str(capture_id), MAX_CHUNKS + 1)
        ).fetchall()
        try:
            chunks = []
            total = 0
            for sequence, start, count, size, sha in rows:
                if sequence != len(chunks) or start != total or size != 44 + count * 2:
                    raise ValueError("chunk timeline")
                chunks.append(CaptureChunk(sequence=sequence, start_sample=start,
                                           sample_count=count, size_bytes=size, sha256=sha))
                total += count
            if (row[1] == "open") != (row[3] is None):
                raise ValueError("state/timestamp")
            hints, decoding_locked = SQLiteCaptureRepository._decoding(connection, capture_id)
            plan = SQLiteCaptureRepository._live_plan(connection, capture_id, hints, decoding_locked)
            return CaptureDetail(capture_id=capture_id, title=row[0], state=row[1],
                                 created_at=row[2], ended_at=row[3], chunk_count=len(chunks),
                                 total_samples=total, chunks=chunks,
                                 decoding_hints=hints, live_plan=plan)
        except (TypeError, ValueError) as exc:
            raise SessionCorrupt from exc

    def create(self, request: CreateCapture):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                identifier = str(request.capture_id)
                if connection.execute("SELECT 1 FROM captures WHERE id=?", (identifier,)).fetchone():
                    saved = self._detail(connection, request.capture_id)
                    if saved.title != request.title:
                        raise SessionConflict
                    return saved
                if connection.execute(
                    "SELECT 1 FROM capture_tombstones WHERE id=?", (identifier,)
                ).fetchone():
                    raise SessionConflict
                if connection.execute("SELECT count(*) FROM captures").fetchone()[0] >= MAX_CAPTURES:
                    raise SessionQuota
                connection.execute("INSERT INTO captures VALUES (?,?,'open',?,NULL)",
                                   (identifier, request.title, datetime.now(UTC).isoformat()))
                return self._detail(connection, request.capture_id)
        finally:
            connection.close()

    def load(self, capture_id: UUID):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                return self._detail(connection, capture_id)
        finally:
            connection.close()

    def list(self, offset=0, limit=20):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                ids = connection.execute(
                    "SELECT id FROM captures ORDER BY created_at DESC,id LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
                return [CaptureSummary(**self._detail(connection, UUID(row[0])).model_dump())
                        for row in ids]
        finally:
            connection.close()

    def append(self, capture_id: UUID, sequence: int, data: bytes):
        count = wav_samples(data)
        if not 0 <= sequence < MAX_CHUNKS:
            raise ValueError("sequence")
        sha = hashlib.sha256(data).hexdigest()
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                previous = connection.execute(
                    "SELECT data FROM capture_chunks WHERE capture_id=? AND sequence=?",
                    (str(capture_id), sequence),
                ).fetchone()
                if previous:
                    try:
                        if hashlib.sha256(previous[0]).hexdigest() != saved.chunks[sequence].sha256:
                            raise ValueError("checksum")
                    except (TypeError, ValueError) as exc:
                        raise SessionCorrupt from exc
                    if previous[0] != data:
                        raise SessionConflict
                    return saved  # Lost acknowledgement retries remain safe even after close.
                if saved.state != "open" or sequence != saved.chunk_count:
                    raise SessionConflict
                if saved.total_samples + count > MAX_SAMPLES:
                    raise SessionQuota
                used = connection.execute(
                    "SELECT coalesce(sum(length(data)),0) FROM capture_chunks"
                ).fetchone()[0]
                if used + len(data) > MAX_CAPTURE_BYTES:
                    raise SessionQuota
                connection.execute("INSERT INTO capture_chunks VALUES (?,?,?,?,?,?)",
                                   (str(capture_id), sequence, saved.total_samples, count, sha, data))
                return self._detail(connection, capture_id)
        finally:
            connection.close()

    def close(self, capture_id: UUID, request: CloseCapture):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                if saved.chunk_count != request.expected_chunks:
                    raise SessionConflict
                if saved.state != "open":
                    if saved.state != request.state:
                        raise SessionConflict
                    return saved
                connection.execute("UPDATE captures SET state=?,ended_at=? WHERE id=?",
                                   (request.state, datetime.now(UTC).isoformat(), str(capture_id)))
                return self._detail(connection, capture_id)
        finally:
            connection.close()

    def audio(self, capture_id: UUID, sequence: int):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                detail = self._detail(connection, capture_id)
                if not 0 <= sequence < detail.chunk_count:
                    raise SessionNotFound
                data = connection.execute(
                    "SELECT data FROM capture_chunks WHERE capture_id=? AND sequence=?",
                    (str(capture_id), sequence),
                ).fetchone()[0]
                try:
                    if (hashlib.sha256(data).hexdigest() != detail.chunks[sequence].sha256
                            or wav_samples(data) != detail.chunks[sequence].sample_count):
                        raise ValueError("checksum")
                except (TypeError, ValueError) as exc:
                    raise SessionCorrupt from exc
                return data
        finally:
            connection.close()

    def delete(self, capture_id: UUID, expected_chunks: int):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                if saved.chunk_count != expected_chunks:
                    raise SessionConflict
                connection.execute("DELETE FROM captures WHERE id=?", (str(capture_id),))
                connection.execute("INSERT INTO capture_tombstones VALUES (?)", (str(capture_id),))
        finally:
            connection.close()


    def _transcript(self, connection, capture_id, sequence, language, saved=None):
        saved = saved or self._detail(connection, capture_id)
        if not 0 <= sequence < saved.chunk_count:
            raise SessionNotFound
        row = connection.execute(
            "SELECT created_at,CASE WHEN length(data) BETWEEN 1 AND ? THEN data ELSE NULL END,"
            "result_sha256,length(data) FROM capture_transcripts "
            "WHERE capture_id=? AND sequence=? AND language=?",
            (MAX_RESULT_BYTES, str(capture_id), sequence, language),
        ).fetchone()
        return self._transcript_row(saved, sequence, language, row)

    @staticmethod
    def _transcript_row(saved, sequence, language, row):
        """Shared validation for individual and bounded batch reads."""
        capture_id = saved.capture_id
        if row is None:
            return None
        try:
            if not 0 < row[3] <= MAX_RESULT_BYTES or hashlib.sha256(row[1]).hexdigest() != row[2]:
                raise ValueError("ASR record checksum or size")
            result = TranscriptionResult.model_validate_json(row[1])
            chunk = saved.chunks[sequence]
            validate_result(result, capture_id, chunk, language, saved.decoding_hints)
            return ChunkTranscript(capture_id=capture_id, sequence=sequence,
                                   requested_language=language, start_sample=chunk.start_sample,
                                   sample_count=chunk.sample_count, created_at=row[0],
                                   result_sha256=row[2], result=result)
        except (ValueError, TypeError) as exc:
            raise SessionCorrupt from exc

    def transcript(self, capture_id: UUID, sequence: int, language: Language):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                return self._transcript(connection, capture_id, sequence, language)
        finally:
            connection.close()

    def export_transcripts(self, capture_id: UUID, language: Language, format: str):
        """Bounded, validated read snapshot; never return a partially checked export."""
        from lecture_copilot.capture.exporting import TranscriptExport

        if language not in ("en", "zh", "auto") or format not in ("json", "txt"):
            raise ValueError("export language or format")
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                saved = self._detail(connection, capture_id)
                if saved.state == "open":
                    raise SessionConflict
                export = TranscriptExport(saved, language, format)
                for chunk in saved.chunks:
                    export.append(self._transcript(
                        connection, capture_id, chunk.sequence, language, saved))
                return export.finish()
        finally:
            connection.close()

    def transcript_index(self, capture_id: UUID, language: Language):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN")
                saved = self._detail(connection, capture_id)
                return self._transcript_index(connection, saved, language)
        finally:
            connection.close()

    def _transcript_index(self, connection, saved, language):
        capture_id = saved.capture_id
        rows = connection.execute(
            "SELECT sequence,result_sha256,length(data) FROM capture_transcripts "
            "WHERE capture_id=? AND language=? ORDER BY sequence LIMIT ?",
            (str(capture_id), language, MAX_CHUNKS + 1),
        ).fetchall()
        try:
            statuses = []
            for sequence, sha, size in rows:
                if not 0 <= sequence < saved.chunk_count or not 0 < size <= MAX_RESULT_BYTES:
                    raise ValueError("ASR record index")
                statuses.append(TranscriptStatus(sequence=sequence, result_sha256=sha,
                                                 source_sha256=saved.chunks[sequence].sha256))
            return TranscriptIndex(capture_id=capture_id, language=language,
                                   chunk_count=saved.chunk_count, completed=statuses,
                                   decoding_hints=saved.decoding_hints,
                                   decoding_locked=self._decoding(connection, capture_id)[1])
        except (TypeError, ValueError) as exc:
            raise SessionCorrupt from exc

    def save_transcript(self, capture_id: UUID, sequence: int, language: Language,
                        result: TranscriptionResult):
        if language not in ("en", "zh", "auto"):
            raise ValueError("language")
        # Revalidate constructed or provider-mutated instances before persistence.
        result = TranscriptionResult.model_validate_json(result.model_dump_json())
        data = result.model_dump_json().encode("utf-8")
        if len(data) > MAX_RESULT_BYTES:
            raise SessionQuota
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                if not 0 <= sequence < saved.chunk_count:
                    raise SessionNotFound
                if saved.state == "open" and not can_decode_open(saved, sequence, language):
                    raise SessionConflict
                validate_result(result, capture_id, saved.chunks[sequence], language, saved.decoding_hints)
                previous = self._transcript(connection, capture_id, sequence, language)
                if previous:
                    return previous  # First committed evidence is immutable, even across workers.
                used = connection.execute(
                    "SELECT coalesce(sum(length(data)),0) FROM capture_transcripts"
                ).fetchone()[0]
                if used + len(data) > MAX_TRANSCRIPT_STORAGE_BYTES:
                    raise SessionQuota
                connection.execute("INSERT INTO capture_transcripts VALUES (?,?,?,?,?,?)",
                                   (str(capture_id), sequence, language,
                                    datetime.now(UTC).isoformat(), data, hashlib.sha256(data).hexdigest()))
                return self._transcript(connection, capture_id, sequence, language)
        finally:
            connection.close()

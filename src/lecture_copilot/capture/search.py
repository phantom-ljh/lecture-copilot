"""Bounded literal search/catch-up over one validated classroom read snapshot."""
import hashlib
import json
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.models import RATE, CaptureDetail
from lecture_copilot.capture.transcripts import ChunkTranscript, Language
from lecture_copilot.notes.models import TimeRange
from lecture_copilot.sessions.repository import SessionConflict, SessionQuota

MAX_SEARCH_SCAN_BYTES = 32 * 1024 * 1024
MAX_SEARCH_OUTPUT_BYTES = 8 * 1024 * 1024


def literal_key(text: str) -> str:
    # Stable across Python/browser Unicode versions; English letters ignore case.
    return re.sub('[A-Z]', lambda match: chr(ord(match[0]) + 32), text)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Language = 'en'
    query: str = Field(default='', max_length=200)
    time_range: TimeRange | None = None
    offset: int = Field(default=0, ge=0, le=1_200_000, strict=True)
    limit: int = Field(default=20, ge=1, le=25, strict=True)
    expected_snapshot_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')

    @field_validator('query')
    @classmethod
    def clean_query(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('query cannot contain control characters')
        try:
            value.encode('utf-8')
        except UnicodeEncodeError as exc:
            raise ValueError('query must be valid Unicode') from exc
        return value.strip()


class SearchChunkStatus(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    state: Literal['missing_transcript', 'empty', 'completed']
    result_sha256: str | None = None


class SearchHit(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    segment_index: int = Field(ge=0, lt=5000)
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start_seconds: float
    end_seconds: float
    text: str
    crosses_requested_boundary: bool
    timestamp_recovery: bool


class SearchPage(BaseModel):
    schema_version: Literal['1'] = '1'
    kind: Literal['classroom_transcript_search'] = 'classroom_transcript_search'
    matching: Literal['ascii-case-insensitive-literal-v1'] = 'ascii-case-insensitive-literal-v1'
    time_basis: Literal['sample_offset_seconds'] = 'sample_offset_seconds'
    capture: CaptureDetail
    request: SearchRequest
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    coverage: list[SearchChunkStatus] = Field(max_length=MAX_CHUNKS)
    total_hits: int = Field(ge=0, le=1_200_000)
    hits: list[SearchHit] = Field(max_length=25)
    sources: list[ChunkTranscript] = Field(max_length=25)


def in_range(start, end, time_range):
    if time_range is None:
        return True
    if start == end:
        return time_range.start_seconds <= start < time_range.end_seconds
    return start < time_range.end_seconds and end > time_range.start_seconds


class SearchStore:
    def search_transcripts(self, capture_id: UUID, request: SearchRequest) -> SearchPage:
        request = SearchRequest.model_validate_json(request.model_dump_json())
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                if capture.state == 'open':
                    raise SessionConflict
                if request.time_range and request.time_range.end_seconds > capture.total_samples / RATE:
                    raise ValueError('range exceeds saved audio duration')
                # Check the complete collection before decoding any rows; no partial search.
                used = connection.execute(
                    'SELECT coalesce(sum(length(data)),0) FROM capture_transcripts '
                    'WHERE capture_id=? AND language=?',
                    (str(capture_id), request.language),
                ).fetchone()[0]
                if used > MAX_SEARCH_SCAN_BYTES:
                    raise SessionQuota
                coverage, hits, sources = [], [], []
                total_hits = 0
                query = literal_key(request.query)
                for chunk in capture.chunks:
                    transcript = self._transcript(connection, capture_id, chunk.sequence, request.language, capture)
                    coverage.append(SearchChunkStatus(sequence=chunk.sequence,
                        state='missing_transcript' if transcript is None else
                              'empty' if not transcript.result.raw_text.strip() else 'completed',
                        result_sha256=transcript.result_sha256 if transcript else None))
                    if transcript is None:
                        continue
                    used_source = False
                    for index, segment in enumerate(transcript.result.segments):
                        start = chunk.start_sample / RATE + segment.start_seconds
                        end = chunk.start_sample / RATE + segment.end_seconds
                        if (not segment.text.strip() or query not in literal_key(segment.text)
                                or not in_range(start, end, request.time_range)):
                            continue
                        if request.offset <= total_hits < request.offset + request.limit:
                            hits.append(SearchHit(sequence=chunk.sequence, segment_index=index,
                                source_transcript_sha256=transcript.result_sha256,
                                start_seconds=start, end_seconds=end, text=segment.text,
                                crosses_requested_boundary=bool(request.time_range and
                                    (start < request.time_range.start_seconds or end > request.time_range.end_seconds)),
                                timestamp_recovery=transcript.result.timestamp_recovery is not None))
                            used_source = True
                        total_hits += 1
                    if used_source:
                        sources.append(transcript)
                snapshot = hashlib.sha256(json.dumps(
                    {'capture': capture.model_dump(mode='json'), 'language': request.language,
                     'coverage': [item.model_dump(mode='json') for item in coverage]},
                    ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False,
                ).encode('utf-8')).hexdigest()
                if request.expected_snapshot_sha256 and request.expected_snapshot_sha256 != snapshot:
                    raise SessionConflict
                page = SearchPage(capture=capture, request=request, snapshot_sha256=snapshot,
                                  coverage=coverage, total_hits=total_hits, hits=hits, sources=sources)
                # Sources are included for independent browser checks, bounded separately from scan.
                if len(page.model_dump_json().encode('utf-8')) > MAX_SEARCH_OUTPUT_BYTES:
                    raise SessionQuota
                return page
        finally:
            connection.close()

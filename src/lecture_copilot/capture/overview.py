"""Bounded whole-class original excerpts; heuristic selection, never synthesis."""
import hashlib
import heapq
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.models import RATE, CaptureDetail
from lecture_copilot.capture.search import SearchChunkStatus, SearchHit, in_range
from lecture_copilot.capture.transcripts import ChunkTranscript, Language
from lecture_copilot.notes.models import TimeRange
from lecture_copilot.sessions.repository import SessionConflict, SessionQuota

MAX_OVERVIEW_SCAN_BYTES = 32 * 1024 * 1024
MAX_OVERVIEW_OUTPUT_BYTES = 8 * 1024 * 1024
CUES = re.compile(r'\b(means|defined|definition|remember|must|therefore|not|never)\b', re.IGNORECASE)


class OverviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    language: Language = 'en'
    time_range: TimeRange | None = None
    max_highlights: int = Field(default=12, ge=1, le=24, strict=True)
    expected_snapshot_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class OverviewPage(BaseModel):
    schema_version: Literal['1'] = '1'
    kind: Literal['classroom_extractive_overview'] = 'classroom_extractive_overview'
    method: Literal['time-buckets-cues-v1'] = 'time-buckets-cues-v1'
    time_basis: Literal['sample_offset_seconds'] = 'sample_offset_seconds'
    capture: CaptureDetail
    request: OverviewRequest
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    coverage: list[SearchChunkStatus] = Field(max_length=MAX_CHUNKS)
    eligible_segment_count: int = Field(ge=0, le=1_200_000)
    omitted_segment_count: int = Field(ge=0, le=1_200_000)
    hits: list[SearchHit] = Field(max_length=24)
    sources: list[ChunkTranscript] = Field(max_length=24)


def priority(text):
    # English discourse markers are surface cues, not semantic importance.
    return 20 * bool(CUES.search(text)) + 10 * any(c.isdecimal() for c in text) + min(len(text.split()), 20)


class OverviewStore:
    def overview(self, capture_id, request):
        request = OverviewRequest.model_validate_json(request.model_dump_json())
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                if capture.state == 'open':
                    raise SessionConflict
                duration = capture.total_samples / RATE
                if request.time_range and request.time_range.end_seconds > duration:
                    raise ValueError('range exceeds saved audio duration')
                used = connection.execute('SELECT coalesce(sum(length(data)),0) FROM capture_transcripts '
                    'WHERE capture_id=? AND language=?', (str(capture_id), request.language)).fetchone()[0]
                if used > MAX_OVERVIEW_SCAN_BYTES:
                    raise SessionQuota
                start = request.time_range.start_seconds if request.time_range else 0
                end = request.time_range.end_seconds if request.time_range else duration
                buckets, best, coverage = {}, [], []
                count = 0
                selected_range = request.time_range or (TimeRange(start_seconds=0, end_seconds=duration) if duration else None)
                for chunk in capture.chunks:
                    source = self._transcript(connection, capture_id, chunk.sequence, request.language, capture)
                    coverage.append(SearchChunkStatus(sequence=chunk.sequence,
                        state='missing_transcript' if source is None else
                              'empty' if not source.result.raw_text.strip() else 'completed',
                        result_sha256=source.result_sha256 if source else None))
                    if source is None:
                        continue
                    for index, segment in enumerate(source.result.segments):
                        absolute_start = chunk.start_sample / RATE + segment.start_seconds
                        absolute_end = chunk.start_sample / RATE + segment.end_seconds
                        if not segment.text.strip() or not in_range(absolute_start, absolute_end, selected_range):
                            continue
                        count += 1
                        # Only bounded identifiers/priorities are retained, not the whole class text.
                        candidate = (priority(segment.text), -chunk.sequence, -index)
                        bucket = min(int((max(absolute_start, start) - start) / (end - start) * request.max_highlights),
                                     request.max_highlights - 1)
                        if bucket not in buckets or candidate > buckets[bucket]:
                            buckets[bucket] = candidate
                        if len(best) < request.max_highlights:
                            heapq.heappush(best, candidate)
                        elif candidate > best[0]:
                            heapq.heapreplace(best, candidate)
                chosen = set(buckets.values())
                for candidate in sorted(best, reverse=True):
                    if len(chosen) >= request.max_highlights:
                        break
                    chosen.add(candidate)
                identifiers = sorted((-sequence, -index) for _, sequence, index in chosen)
                snapshot = hashlib.sha256(json.dumps({'capture': capture.model_dump(mode='json'),
                    'language': request.language, 'coverage': [c.model_dump(mode='json') for c in coverage]},
                    ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
                if request.expected_snapshot_sha256 and request.expected_snapshot_sha256 != snapshot:
                    raise SessionConflict
                hits, sources, indexed = [], [], {}
                # Re-read selected sources in the same snapshot; bounded retained full evidence.
                for sequence, index in identifiers:
                    if sequence not in indexed:
                        indexed[sequence] = self._transcript(connection, capture_id, sequence, request.language, capture)
                        sources.append(indexed[sequence])
                    source = indexed[sequence]; segment = source.result.segments[index]
                    absolute_start = source.start_sample / RATE + segment.start_seconds
                    absolute_end = source.start_sample / RATE + segment.end_seconds
                    hits.append(SearchHit(sequence=sequence, segment_index=index, text=segment.text,
                        source_transcript_sha256=source.result_sha256, start_seconds=absolute_start, end_seconds=absolute_end,
                        crosses_requested_boundary=bool(request.time_range and (absolute_start < start or absolute_end > end)),
                        timestamp_recovery=source.result.timestamp_recovery is not None))
                page = OverviewPage(capture=capture, request=request, snapshot_sha256=snapshot, coverage=coverage,
                    eligible_segment_count=count, omitted_segment_count=count - len(hits), hits=hits, sources=sources)
                if len(page.model_dump_json().encode()) > MAX_OVERVIEW_OUTPUT_BYTES:
                    raise SessionQuota
                return page
        finally:
            connection.close()

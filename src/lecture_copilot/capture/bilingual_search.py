"""Literal retrieval of saved Chinese translations with complete original evidence."""
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.models import RATE, CaptureDetail
from lecture_copilot.capture.search import SearchRequest, in_range, literal_key
from lecture_copilot.capture.transcripts import ChunkTranscript
from lecture_copilot.capture.translations import ChunkTranslation, TranslationStatus, eligibility
from lecture_copilot.sessions.repository import SessionConflict, SessionQuota

MAX_BILINGUAL_SCAN_BYTES = 32 * 1024 * 1024
MAX_BILINGUAL_OUTPUT_BYTES = 8 * 1024 * 1024


class BilingualSearchHit(BaseModel):
    sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    source_transcript_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    translation_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start_seconds: float
    end_seconds: float
    text: str
    crosses_requested_boundary: bool
    timestamp_recovery: bool
    requires_numeric_review: bool


class BilingualSearchPage(BaseModel):
    schema_version: Literal['1'] = '1'
    kind: Literal['classroom_translation_search'] = 'classroom_translation_search'
    matching: Literal['ascii-case-insensitive-literal-v1'] = 'ascii-case-insensitive-literal-v1'
    time_basis: Literal['sample_offset_seconds'] = 'sample_offset_seconds'
    alignment: Literal['whole-audio-chunk-v1'] = 'whole-audio-chunk-v1'
    capture: CaptureDetail
    request: SearchRequest
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    coverage: list[TranslationStatus] = Field(max_length=MAX_CHUNKS)
    total_hits: int = Field(ge=0, le=MAX_CHUNKS)
    hits: list[BilingualSearchHit] = Field(max_length=25)
    sources: list[ChunkTranscript] = Field(max_length=25)
    translations: list[ChunkTranslation] = Field(max_length=25)


class BilingualSearchStore:
    def search_translations(self, capture_id, request):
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
                used = 0
                for table in ('capture_transcripts', 'capture_translations'):
                    used += connection.execute(
                        f'SELECT coalesce(sum(length(data)),0) FROM {table} WHERE capture_id=? AND language=?',
                        (str(capture_id), request.language),
                    ).fetchone()[0]
                if used > MAX_BILINGUAL_SCAN_BYTES:
                    raise SessionQuota
                coverage, hits, sources, translations = [], [], [], []
                total_hits = 0
                query = literal_key(request.query)
                for chunk in capture.chunks:
                    source = self._transcript(connection, capture_id, chunk.sequence, request.language, capture)
                    translated = self._translation(connection, source)
                    coverage.append(TranslationStatus(sequence=chunk.sequence,
                        state='completed' if translated else eligibility(source),
                        source_transcript_sha256=source.result_sha256 if source else None,
                        translation_sha256=translated.translation_sha256 if translated else None))
                    if translated is None:
                        continue
                    start = chunk.start_sample / RATE
                    end = (chunk.start_sample + chunk.sample_count) / RATE
                    if query not in literal_key(translated.result.translated_text) or not in_range(start, end, request.time_range):
                        continue
                    if request.offset <= total_hits < request.offset + request.limit:
                        hits.append(BilingualSearchHit(sequence=chunk.sequence,
                            source_transcript_sha256=source.result_sha256,
                            translation_sha256=translated.translation_sha256,
                            start_seconds=start, end_seconds=end, text=translated.result.translated_text,
                            crosses_requested_boundary=bool(request.time_range and
                                (start < request.time_range.start_seconds or end > request.time_range.end_seconds)),
                            timestamp_recovery=source.result.timestamp_recovery is not None,
                            requires_numeric_review=translated.result.numeric_review.requires_review))
                        sources.append(source); translations.append(translated)
                    total_hits += 1
                snapshot = hashlib.sha256(json.dumps(
                    {'capture': capture.model_dump(mode='json'), 'language': request.language,
                     'coverage': [item.model_dump(mode='json') for item in coverage],
                     'alignment': 'whole-audio-chunk-v1'},
                    ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False,
                ).encode('utf-8')).hexdigest()
                if request.expected_snapshot_sha256 and request.expected_snapshot_sha256 != snapshot:
                    raise SessionConflict
                page = BilingualSearchPage(capture=capture, request=request, snapshot_sha256=snapshot,
                    coverage=coverage, total_hits=total_hits, hits=hits, sources=sources, translations=translations)
                if len(page.model_dump_json().encode('utf-8')) > MAX_BILINGUAL_OUTPUT_BYTES:
                    raise SessionQuota
                return page
        finally:
            connection.close()

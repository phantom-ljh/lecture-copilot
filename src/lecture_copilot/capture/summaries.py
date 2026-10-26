"""Snapshots over four committed audio chunks (up to two minutes); no recursive summary input."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from lecture_copilot.capture.limits import MAX_CHUNKS
from lecture_copilot.capture.live import LIVE_SEGMENT_SAMPLES
from lecture_copilot.sessions.repository import SessionConflict, SessionNotFound
from lecture_copilot.summaries.models import (
    MAX_INPUT_CHARS,
    MAX_INPUT_SEGMENTS,
    WINDOW_CHUNKS,
    Evidence,
    Hash,
    Language,
    StrictModel,
    SummaryFailed,
    SummaryInput,
    SummaryOutput,
    SummarySource,
    validate_draft,
    validate_generated_language,
)
from lecture_copilot.summaries.quality import validate_generated_terms


class GenerateSummary(StrictModel):
    language: Language = 'en'
    input_sha256: Hash


class SavedSummary(StrictModel):
    capture_id: UUID
    end_sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    requested_language: Language
    created_at: datetime
    summary_sha256: Hash
    source: SummaryInput
    output: SummaryOutput


class SummaryStatus(StrictModel):
    end_sequence: int = Field(ge=0, lt=MAX_CHUNKS)
    state: Literal['missing_transcript', 'input_too_large', 'pending', 'completed']
    input_sha256: Hash | None = None
    summary_sha256: Hash | None = None


class SummaryIndex(StrictModel):
    capture_id: UUID
    language: Language
    chunk_count: int = Field(ge=0, le=MAX_CHUNKS)
    window_chunks: Literal[4] = WINDOW_CHUNKS
    entries: list[SummaryStatus] = Field(max_length=(MAX_CHUNKS + WINDOW_CHUNKS - 1) // WINDOW_CHUNKS)


def window_ends(count, open_capture=False):
    if open_capture:
        return list(range(WINDOW_CHUNKS - 1, count, WINDOW_CHUNKS))
    return [min(start + WINDOW_CHUNKS, count) - 1 for start in range(0, count, WINDOW_CHUNKS)]


def build_input(capture, end_sequence, language, transcripts):
    if capture.state == 'open' and (capture.live_plan is None or not capture.live_plan.summarize_chinese
                                    or capture.live_plan.language != language):
        raise SessionConflict
    if end_sequence not in window_ends(capture.chunk_count, capture.state == 'open'):
        raise SessionNotFound
    if any(raw is None for raw in transcripts):
        raise SessionConflict
    if capture.state == 'open' and any(raw.sample_count not in LIVE_SEGMENT_SAMPLES for raw in transcripts):
        raise SessionConflict
    sources, segments, chars = [], [], 0
    for raw in transcripts:
        sources.append(SummarySource(sequence=raw.sequence, transcript_sha256=raw.result_sha256,
            audio_sha256=raw.result.source.sha256, start_sample=raw.start_sample,
            sample_count=raw.sample_count, detected_language=raw.result.language,
            timestamp_recovery=raw.result.timestamp_recovery is not None))
        for index, segment in enumerate(raw.result.segments):
            if segment.text.strip():
                chars += len(segment.text)
                if chars > MAX_INPUT_CHARS or len(segments) >= MAX_INPUT_SEGMENTS:
                    raise ValueError('summary input budget exceeded; no silent truncation')
                segments.append(Evidence(id=f'{raw.sequence}:{index}', sequence=raw.sequence,
                    segment_index=index, start_seconds=segment.start_seconds,
                    end_seconds=segment.end_seconds, text=segment.text))
    return SummaryInput(capture_id=capture.capture_id, requested_language=language,
                        end_sequence=end_sequence, sources=sources, segments=segments)


def verify_output(output, source):
    if output.input_sha256 != source.sha256:
        raise ValueError('summary input mismatch')
    validate_draft(output.draft, source)


def generate_summary(repository, service, capture_id, end_sequence, language, input_sha256):
    source = repository.summary_input(capture_id, end_sequence, language)
    if source.sha256 != input_sha256:
        raise SessionConflict
    previous = repository.summary(capture_id, end_sequence, language)
    if previous:
        return previous
    if not source.segments:
        output = SummaryOutput(input_sha256=source.sha256, draft={'points': []},
            engine='no-speech-v1', model_name='none', request_sha256=source.sha256, inference_seconds=0)
    else:
        try:
            output = service.summarize(source.model_copy(deep=True))
            output = SummaryOutput.model_validate_json(output.model_dump_json())
            verify_output(output, source)
            validate_generated_language(output.draft)
            validate_generated_terms(output.draft, source)
        except (ValueError, TypeError, AttributeError) as exc:
            raise SummaryFailed from exc
    return repository.save_summary(capture_id, end_sequence, language, source, output)

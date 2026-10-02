"""Extract whole native segments; never synthesize or correct lecture statements."""

import hashlib
import re
from collections import Counter
from heapq import nsmallest
from typing import Protocol

from lecture_copilot.asr.models import TranscriptSegment
from lecture_copilot.notes.models import Highlight, NotesRequest, NotesResult, TimeRange

_STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "here",
        "him",
        "his",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    ]
)
_MARKERS = re.compile(
    r"\b(means|defined|definition|remember|must|therefore|not|never)\b", re.IGNORECASE
)
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def overlaps(segment: TranscriptSegment, time_range: TimeRange) -> bool:
    # Half-open ranges; point segments are retained only if their point is inside.
    if segment.start_seconds == segment.end_seconds:
        return time_range.start_seconds <= segment.start_seconds < time_range.end_seconds
    return (
        segment.start_seconds < time_range.end_seconds
        and segment.end_seconds > time_range.start_seconds
    )


class NotesExtractor(Protocol):
    def extract(self, request: NotesRequest) -> NotesResult: ...


class ExtractiveNotesService:
    def extract(self, request: NotesRequest) -> NotesResult:
        transcript = request.transcript
        time_range = request.time_range or TimeRange(
            start_seconds=0, end_seconds=transcript.duration_seconds
        )
        eligible = [
            (index, segment)
            for index, segment in enumerate(transcript.segments)
            if segment.text.strip() and overlaps(segment, time_range)
        ]
        token_sets = [
            {
                t.casefold()
                for t in _TOKEN.findall(segment.text)
                if len(t) > 1 and t.casefold() not in _STOP_WORDS
            }
            for _, segment in eligible
        ]
        frequencies = Counter(token for tokens in token_sets for token in tokens)
        scores = [
            sum(min(frequencies[t], 4) for t in tokens) / max(len(tokens), 1)
            + bool(_MARKERS.search(segment.text))
            + 0.5 * any(c.isdecimal() for c in segment.text)
            for tokens, (_, segment) in zip(token_sets, eligible)
        ]
        # Distribute representatives across the requested time span. Each nonempty
        # time bucket contributes its highest-scoring segment, with index ties stable.
        buckets: dict[int, list[int]] = {}
        width = time_range.end_seconds - time_range.start_seconds
        for position, (_, segment) in enumerate(eligible):
            offset = max(segment.start_seconds, time_range.start_seconds) - time_range.start_seconds
            bucket = min(int(offset / width * request.max_highlights), request.max_highlights - 1)
            buckets.setdefault(bucket, []).append(position)
        chosen = {
            max(positions, key=lambda p: (scores[p], -eligible[p][0]))
            for positions in buckets.values()
        }
        # Sparse timestamps must not reduce the requested count unnecessarily.
        slots = request.max_highlights - len(chosen)
        if slots > 0:
            chosen.update(
                nsmallest(
                    slots,
                    (p for p in range(len(eligible)) if p not in chosen),
                    key=lambda p: (-scores[p], eligible[p][0]),
                )
            )
        highlights = [
            Highlight(
                segment_index=index,
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                text=segment.text,
                crosses_requested_boundary=(
                    segment.start_seconds < time_range.start_seconds
                    or segment.end_seconds > time_range.end_seconds
                ),
            )
            for position, (index, segment) in enumerate(eligible)
            if position in chosen
        ]
        warnings = ["asr_unverified", "extractive_selection"]
        if any(h.crosses_requested_boundary for h in highlights):
            warnings.append("range_boundary_segments")
        if transcript.timestamp_recovery:
            warnings.append("timestamp_recovery")
        if not transcript.raw_text.strip():
            warnings.append("no_speech")
        elif not eligible:
            warnings.append("no_segments_in_range")
        return NotesResult(
            request_id=request.request_id,
            source=transcript.source,
            source_text_sha256=hashlib.sha256(transcript.raw_text.encode("utf-8")).hexdigest(),
            source_language=transcript.language,
            source_duration_seconds=transcript.duration_seconds,
            course=transcript.course,
            time_range=time_range,
            eligible_segment_count=len(eligible),
            omitted_segment_count=len(eligible) - len(highlights),
            highlights=highlights,
            warnings=warnings,
        )


def validate_notes(result: NotesResult, request: NotesRequest) -> None:
    """Enforce provenance even if a future replaceable extractor is faulty."""
    transcript = request.transcript
    time_range = request.time_range or TimeRange(
        start_seconds=0, end_seconds=transcript.duration_seconds
    )
    eligible = {
        i
        for i, segment in enumerate(transcript.segments)
        if segment.text.strip() and overlaps(segment, time_range)
    }
    expected_hash = hashlib.sha256(transcript.raw_text.encode("utf-8")).hexdigest()
    if (
        result.request_id != request.request_id
        or result.source != transcript.source
        or result.source_text_sha256 != expected_hash
        or result.course != transcript.course
        or result.source_language != transcript.language
        or result.source_duration_seconds != transcript.duration_seconds
        or result.time_range != time_range
        or result.eligible_segment_count != len(eligible)
        or len(result.highlights) > request.max_highlights
        or result.omitted_segment_count != len(eligible) - len(result.highlights)
        or (eligible and not result.highlights)
    ):
        raise ValueError("notes source or coverage mismatch")
    previous = -1
    for highlight in result.highlights:
        if highlight.segment_index not in eligible or highlight.segment_index <= previous:
            raise ValueError("notes indices must be eligible, unique and ordered")
        segment = transcript.segments[highlight.segment_index]
        crosses = (
            segment.start_seconds < time_range.start_seconds
            or segment.end_seconds > time_range.end_seconds
        )
        if (
            highlight.text != segment.text
            or highlight.start_seconds != segment.start_seconds
            or highlight.end_seconds != segment.end_seconds
            or highlight.crosses_requested_boundary != crosses
        ):
            raise ValueError("notes must preserve source segments exactly")
        previous = highlight.segment_index
    expected_warnings = ["asr_unverified", "extractive_selection"]
    if any(h.crosses_requested_boundary for h in result.highlights):
        expected_warnings.append("range_boundary_segments")
    if transcript.timestamp_recovery:
        expected_warnings.append("timestamp_recovery")
    if not transcript.raw_text.strip():
        expected_warnings.append("no_speech")
    elif not eligible:
        expected_warnings.append("no_segments_in_range")
    if result.warnings != expected_warnings:
        raise ValueError("notes warnings must reflect the source and selected range")

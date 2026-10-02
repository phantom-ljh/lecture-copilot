"""Exact reviewed-label matches provide references, never speech corrections."""

import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, Field

from lecture_copilot.asr.models import CourseBinding
from lecture_copilot.context.models import ContextSource
from lecture_copilot.courses.models import SavedCourse
from lecture_copilot.retrieval.models import RetrievalHit
from lecture_copilot.retrieval.service import effective_entries


class SegmentLinks(BaseModel):
    segment_index: int = Field(ge=0)
    matches: list[RetrievalHit] = Field(max_length=3)
    omitted_matches: int = Field(ge=0)


class CourseLinks(BaseModel):
    method: Literal["exact-label-v1"] = "exact-label-v1"
    course: CourseBinding
    sources: list[ContextSource]
    segments: list[SegmentLinks] = Field(max_length=12)


def normalize(text: str) -> str:
    # Use the same NFKC/lowercase/whitespace policy as the browser verifier.
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def label_pattern(label: str):
    phrase = normalize(label)
    if not 2 <= len(phrase) <= 120:
        return None
    # Word boundaries prevent tax/taxation and CVP/SCVP false matches.
    left = r"(?<!\w)" if phrase[0].isalnum() and not "\u3400" <= phrase[0] <= "\u9fff" else ""
    right = r"(?!\w)" if phrase[-1].isalnum() and not "\u3400" <= phrase[-1] <= "\u9fff" else ""
    return re.compile(left + re.escape(phrase) + right)


def label_matches(label: str, text: str) -> bool:
    pattern = label_pattern(label)
    return bool(pattern and pattern.search(normalize(text)))


def link_course(notes, course: SavedCourse) -> CourseLinks:
    entries = list(effective_entries(course, include_candidates=False))
    if len(entries) > 2000:
        raise ValueError("course entry budget exceeded")
    patterns = [(entry, label_pattern(entry.label)) for entry in entries]
    groups = []
    used_sources = set()
    evidence_bytes = 0
    for highlight in notes.highlights:
        speech = normalize(highlight.text)
        candidates = [entry for entry, pattern in patterns if pattern and pattern.search(speech)]
        candidates.sort(key=lambda e: (e.status != "confirmed", -len(normalize(e.label))))
        matches = []
        for original in candidates[:3]:
            evidence_bytes += len(
                json.dumps(original.model_dump(mode="json"), ensure_ascii=False).encode("utf-8")
            )
            if evidence_bytes > 2 * 1024 * 1024:
                raise ValueError("linked evidence budget exceeded")
            entry = original.model_copy(deep=True)
            entry.score = 0  # No semantic relevance/confidence score is claimed.
            entry.matched_tokens = [normalize(entry.label)]
            used_sources.update(e.source_document_id for e in entry.evidence)
            matches.append(entry)
        groups.append(
            SegmentLinks(
                segment_index=highlight.segment_index,
                matches=matches,
                omitted_matches=max(0, len(candidates) - 3),
            )
        )
    pack = course.original_pack
    return CourseLinks(
        course=CourseBinding(
            course_id=pack.course_id,
            course_version=course.version,
            course_name=pack.course_name,
            content_fingerprint=pack.content_fingerprint,
        ),
        sources=[s for s in pack.sources if s.source.id in used_sources],
        segments=groups,
    )

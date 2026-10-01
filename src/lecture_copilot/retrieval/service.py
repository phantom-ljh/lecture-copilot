"""Provider-neutral retrieval using only effective course entries, never inferred answers."""

import re
import unicodedata
from collections.abc import Iterator
from typing import Protocol

from lecture_copilot.courses.models import SavedCourse
from lecture_copilot.retrieval.models import (
    PhraseHintsResponse,
    RetrievalHit,
    SearchRequest,
    SearchResponse,
)


class CourseRetriever(Protocol):
    def search(self, course: SavedCourse, request: SearchRequest) -> SearchResponse: ...

    def phrases(self, course: SavedCourse) -> PhraseHintsResponse: ...


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def tokens(text: str) -> set[str]:
    # Latin/Unicode words use whole tokens; contiguous Chinese runs use bigrams.
    # Isolated Chinese characters remain individual tokens.
    normalized = normalize(text)
    result = set(re.findall(r"[^\W_]+", re.sub(r"[\u3400-\u9fff]+", " ", normalized)))
    for run in re.findall(r"[\u3400-\u9fff]+", normalized):
        result.update(run[index : index + 2] for index in range(len(run) - 1))
        if len(run) == 1:
            result.add(run)
    return result


def effective_entries(course: SavedCourse, include_candidates: bool) -> Iterator[RetrievalHit]:
    latest = {(event.category, event.item_index): event for event in course.history}
    pack = course.original_pack
    for category in ("topics", "glossary", "acronyms", "formulas"):
        for index, original in enumerate(getattr(pack, category)):
            if category == "topics":
                label, value = original.name, " / ".join(original.section_path)
            elif category == "glossary":
                label, value = original.term, original.definition
            elif category == "acronyms":
                label, value = original.acronym, original.expansion
            else:
                label, value = original.text, ""
            event = latest.get((category, index))
            status = (
                "confirmed"
                if event
                else ("candidate" if category in ("glossary", "acronyms") else "extracted")
            )
            if status == "candidate" and not include_candidates:
                continue
            yield RetrievalHit(
                category=category,
                item_index=index,
                label=event.label if event else label,
                value=event.value if event else value,
                status=status,
                original_label=label,
                original_value=value,
                evidence=original.evidence,
            )


class LexicalCourseRetriever:
    def search(self, course: SavedCourse, request: SearchRequest) -> SearchResponse:
        query_tokens = tokens(request.query)
        if not query_tokens:
            raise ValueError("query must contain searchable words or Chinese characters")
        hits = []
        for entry in effective_entries(course, request.include_candidates):
            label_matches = query_tokens & tokens(entry.label)
            value_matches = query_tokens & tokens(entry.value)
            matched = label_matches | value_matches
            if not matched:
                continue  # Confirmation never creates relevance for an unrelated entry.
            entry.matched_tokens = sorted(matched)
            entry.score = len(label_matches) * 4 + len(value_matches - label_matches)
            if normalize(request.query) == normalize(entry.label):
                entry.score += 12
            hits.append(entry)
        # Stable source order breaks equal score/status ties; confirmed wins relevance ties only.
        hits.sort(key=lambda hit: (-hit.score, hit.status != "confirmed"))
        return SearchResponse(
            course_id=course.original_pack.course_id,
            course_version=course.version,
            content_fingerprint=course.original_pack.content_fingerprint,
            query=request.query,
            total_matches=len(hits),
            hits=hits[: request.limit],
        )

    def phrases(self, course: SavedCourse) -> PhraseHintsResponse:
        phrases, seen, warnings = [], set(), []
        entries = list(effective_entries(course, include_candidates=False))
        # Keep human-confirmed terms ahead of headings within the finite hint budget.
        entries.sort(key=lambda entry: entry.status != "confirmed")
        for entry in entries:
            if entry.category == "formulas":
                continue
            for phrase in [entry.label, *([entry.value] if entry.category == "acronyms" else [])]:
                phrase = " ".join(phrase.split())
                if not phrase or normalize(phrase) in seen:
                    continue
                if len(phrase) > 120:
                    if "long_phrase_skipped" not in warnings:
                        warnings.append("long_phrase_skipped")
                    continue
                seen.add(normalize(phrase))
                if len(phrases) == 200:
                    if "phrase_hints_truncated" not in warnings:
                        warnings.append("phrase_hints_truncated")
                    continue
                phrases.append(phrase)
        return PhraseHintsResponse(
            course_id=course.original_pack.course_id,
            course_version=course.version,
            content_fingerprint=course.original_pack.content_fingerprint,
            phrases=phrases,
            warnings=warnings,
        )

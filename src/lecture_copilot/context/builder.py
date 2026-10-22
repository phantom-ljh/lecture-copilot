from __future__ import annotations

import json
import re
from collections import defaultdict
from hashlib import sha256
from typing import Protocol

from lecture_copilot.context.models import (
    AcronymEntry,
    ContextEvidence,
    ContextSource,
    CourseContextPack,
    FormulaEntry,
    GlossaryEntry,
    Topic,
)
from lecture_copilot.ingestion.models import ElementKind, ParsedDocument, ParsedElement
from lecture_copilot.models import Course

BUILDER_VERSION = "0.2.0"
DEFINITION = re.compile(
    r"^\s*(?P<term>[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff /()'’\-]{1,79}?)"
    r"\s*(?P<separator>[:：]|\s+means\s+|\s+is defined as\s+)\s*(?P<definition>\S.+?)\s*$",
    re.IGNORECASE,
)
# Colon-delimited syllabus structure is not a term definition. Keep numbered
# lesson/week lines as source-bound topics even when native PDF parsing flattens
# them into paragraphs. Require a numeric lesson prefix to preserve real
# definitions such as "Lecture number: an identifier".
OUTLINE_LESSON = re.compile(r"lecture(?:\s+(?:no\.?|number))?", re.IGNORECASE)
OUTLINE_WEEK = re.compile(r"week\s+\d+", re.IGNORECASE)
OUTLINE_METADATA = re.compile(
    r"(?:intended\s+audience|course\s+(?:outline|plan)|about\s+(?:the\s+)?instructor)",
    re.IGNORECASE,
)
LESSON_NUMBER = re.compile(r"^\d+(?:\.\d+)*(?:\s+|[.)]\s*)\S")
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
STOP_WORDS = {"a", "an", "and", "of", "the", "for", "to", "in"}


class ContextBuildError(ValueError):
    pass


class ContextBuilder(Protocol):
    def build(self, course: Course, documents: list[ParsedDocument]) -> CourseContextPack: ...


def _evidence(element: ParsedElement, start: int, end: int) -> ContextEvidence:
    return ContextEvidence(
        source_document_id=element.source_document_id,
        element_id=element.id,
        element_index=element.element_index,
        start_char=start,
        end_char=end,
        quote=element.text[start:end],
        locator=element.locator.model_copy(deep=True),
        additional_locators=[
            location.model_copy(deep=True) for location in element.additional_locators
        ],
    )


def _matches_initials(expansion: str, acronym: str) -> bool:
    words = WORD.findall(expansion)
    all_initials = "".join(word[0] for word in words).upper()
    filtered = "".join(word[0] for word in words if word.casefold() not in STOP_WORDS).upper()
    return acronym in {all_initials, filtered}


def _acronyms(text: str):
    # Explicit pairs only; uppercase text alone is not enough evidence.
    for match in re.finditer(r"\((?P<short>[A-Z][A-Z0-9]{1,11})\)", text):
        words = list(WORD.finditer(text[max(0, match.start() - 160) : match.start()]))
        offset = max(0, match.start() - 160)
        for count in range(1, min(12, len(words)) + 1):
            start = offset + words[-count].start()
            expansion = text[start : match.start()].strip()
            if _matches_initials(expansion, match["short"]) and not re.search(
                r"[.!?:;]", expansion
            ):
                yield match["short"], expansion, start, match.end()
                break
    for match in re.finditer(
        r"\b(?P<short>[A-Z][A-Z0-9]{1,11})\s*\((?P<long>[^()\n]{2,160})\)", text
    ):
        if _matches_initials(match["long"], match["short"]):
            yield match["short"], match["long"].strip(), match.start(), match.end()


class RuleBasedContextBuilder:
    """Extract explicit course context without inventing definitions or semantic topics."""

    def build(self, course: Course, documents: list[ParsedDocument]) -> CourseContextPack:
        if not documents or len(documents) > 20:
            raise ContextBuildError("Provide between 1 and 20 parsed documents")
        ids = [document.source.id for document in documents]
        if len(ids) != len(set(ids)):
            raise ContextBuildError("Document IDs must be unique")
        if sum(len(document.elements) for document in documents) > 20000:
            raise ContextBuildError("Context build exceeds the element limit")
        size = sum(
            len(element.text) + sum(len(str(value)) for value in element.metadata.values())
            for document in documents
            for element in document.elements
        )
        if size > 1_000_000:
            raise ContextBuildError("Context build exceeds the text/metadata limit")

        topics: dict[tuple[str, ...], Topic] = {}
        glossary: dict[tuple[str, str], GlossaryEntry] = {}
        acronyms: dict[tuple[str, str], AcronymEntry] = {}
        formulas: dict[str, FormulaEntry] = {}
        warnings = ["rule_based_candidates_require_review"]
        readable = False
        for document in documents:
            for element in document.elements:
                text = element.text.strip()
                readable = readable or bool(text)
                if not text:
                    continue
                if element.kind in {ElementKind.TITLE, ElementKind.HEADING}:
                    if len(text) > 200:
                        warnings.append("long_heading_skipped")
                    else:
                        path = list(element.locator.section_path)
                        if not path or path[-1] != text:
                            path.append(text)
                        key = tuple(part.casefold() for part in path)
                        entry = topics.setdefault(
                            key, Topic(name=text, section_path=path, evidence=[])
                        )
                        entry.evidence.append(_evidence(element, 0, len(element.text)))
                if element.kind is ElementKind.FORMULA:
                    entry = formulas.setdefault(text, FormulaEntry(text=text, evidence=[]))
                    entry.evidence.append(_evidence(element, 0, len(element.text)))
                if element.kind not in {ElementKind.PARAGRAPH, ElementKind.LIST_ITEM}:
                    continue
                offset = 0
                for line in element.text.splitlines(keepends=True):
                    if len(line) <= 500:
                        definition = DEFINITION.fullmatch(line.strip())
                        if definition:
                            term, meaning = (
                                definition["term"].strip(),
                                definition["definition"].strip(),
                            )
                            structural = (OUTLINE_WEEK.fullmatch(term) is not None
                                          or (OUTLINE_LESSON.fullmatch(term) is not None
                                              and LESSON_NUMBER.match(meaning) is not None))
                            metadata = OUTLINE_METADATA.fullmatch(term) is not None
                            if structural or metadata:
                                warnings.append("course_outline_metadata_not_glossary")
                                if structural:
                                    heading = line.strip()
                                    if len(heading) > 200:
                                        warnings.append("long_heading_skipped")
                                    else:
                                        path = [*element.locator.section_path, heading]
                                        key = tuple(part.casefold() for part in path)
                                        topic = topics.setdefault(key, Topic(
                                            name=heading, section_path=path, evidence=[]))
                                        topic.evidence.append(_evidence(
                                            element, offset, offset + len(line.rstrip("\r\n"))))
                                definition = None
                            if definition is not None:
                                key = (term.casefold(), meaning.casefold())
                                entry = glossary.setdefault(
                                    key,
                                    GlossaryEntry(
                                        term=term,
                                        definition=meaning,
                                        extraction_rule="explicit_definition",
                                        evidence=[],
                                    ),
                                )
                                entry.evidence.append(
                                    _evidence(element, offset, offset + len(line.rstrip("\r\n")))
                                )
                        for short, expansion, start, end in _acronyms(line):
                            key = (short, expansion.casefold())
                            acronym = acronyms.setdefault(
                                key,
                                AcronymEntry(
                                    acronym=short,
                                    expansion=expansion,
                                    evidence=[],
                                ),
                            )
                            acronym.evidence.append(
                                _evidence(element, offset + start, offset + end)
                            )
                    else:
                        warnings.append("long_line_skipped")
                    offset += len(line)
        if not readable:
            warnings.append("no_readable_text")
        if not topics:
            warnings.append("no_explicit_topics")
        for items, field, warning in [
            (glossary.values(), "term", "conflicting_glossary_definitions"),
            (acronyms.values(), "acronym", "conflicting_acronym_expansions"),
        ]:
            counts: dict[str, int] = defaultdict(int)
            for entry in items:
                counts[getattr(entry, field).casefold()] += 1
            if any(count > 1 for count in counts.values()):
                warnings.append(warning)

        phrases = [entry.name for entry in topics.values()]
        phrases += [entry.term for entry in glossary.values()]
        phrases += [
            phrase for entry in acronyms.values() for phrase in [entry.acronym, entry.expansion]
        ]
        hints: dict[str, str] = {}
        for phrase in phrases:
            if len(phrase) <= 120:
                hints.setdefault(phrase.casefold(), phrase)
        if len(hints) > 200:
            warnings.append("phrase_hints_truncated")
        # Generated UUIDs do not change the content fingerprint upon re-parsing.
        canonical = {
            "builder_version": BUILDER_VERSION,
            "course_name": course.name,
            "documents": [
                document.model_dump(
                    mode="json",
                    exclude={
                        "source": {"id"},
                        "elements": {"__all__": {"id", "source_document_id"}},
                    },
                )
                for document in documents
            ],
        }
        fingerprint = sha256(
            json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        return CourseContextPack(
            content_fingerprint=fingerprint,
            course_id=course.id,
            course_name=course.name,
            sources=[
                ContextSource(
                    source=document.source,
                    parser_name=document.parser_name,
                    parser_version=document.parser_version,
                    element_count=len(document.elements),
                    warnings=document.warnings,
                )
                for document in documents
            ],
            topics=list(topics.values()),
            glossary=list(glossary.values()),
            acronyms=list(acronyms.values()),
            formulas=list(formulas.values()),
            asr_phrase_hints=list(hints.values())[:200],
            warnings=list(dict.fromkeys(warnings)),
        )

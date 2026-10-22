"""Select reviewed labels without definitions, guessed terms or speech rewriting."""
import hashlib
import unicodedata

from lecture_copilot.asr.models import (
    ASRDecodingHints,
    ASRHintPhrase,
    ASRHintReference,
    CourseBinding,
)
from lecture_copilot.retrieval.service import effective_entries, normalize


def build_decoding_hints(course, hint_items: list[ASRHintReference] | None = None) -> ASRDecodingHints:
    entries = [e for e in effective_entries(course, include_candidates=False)
               if e.status == "confirmed"]
    if hint_items is not None:
        keys = {(item.category, item.item_index) for item in hint_items}
        if not 1 <= len(hint_items) <= 16 or len(keys) != len(hint_items):
            raise ValueError("select between 1 and 16 distinct confirmed terms")
        available = {(e.category, e.item_index) for e in entries}
        if not keys <= available:
            raise ValueError("selected terms are missing or unconfirmed; reopen the course")
        entries = [e for e in entries if (e.category, e.item_index) in keys]
    selected, seen, omitted = [], set(), 0
    for entry in entries:
        label = " ".join(entry.label.split())
        key = normalize(label)
        if key in seen:
            if hint_items is not None:
                raise ValueError("selected terms repeat the same normalized label")
            continue
        seen.add(key)
        prompt = ", ".join([*(p.text for p in selected), label])
        if (not label or len(label) > 120 or len(selected) == 16 or len(prompt) > 400
                or any(unicodedata.category(c).startswith("C") for c in label)):
            if hint_items is not None:
                raise ValueError("selected terms exceed the prompt budget or contain unusable labels")
            omitted += 1
            continue
        selected.append(ASRHintPhrase(
            text=label, category=entry.category, item_index=entry.item_index,
        ))
    if not selected:
        raise ValueError("confirm at least one usable course term before enabling ASR hints")
    prompt = ", ".join(p.text for p in selected)
    return ASRDecodingHints(
        course=CourseBinding(
            course_id=course.original_pack.course_id, course_version=course.version,
            course_name=course.original_pack.course_name,
            content_fingerprint=course.original_pack.content_fingerprint,
        ),
        phrases=selected, prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        omitted_count=omitted,
    )

"""Select reviewed labels without definitions, guessed terms or speech rewriting."""
import hashlib
import unicodedata

from lecture_copilot.asr.models import ASRDecodingHints, ASRHintPhrase, CourseBinding
from lecture_copilot.retrieval.service import effective_entries, normalize


def build_decoding_hints(course) -> ASRDecodingHints:
    selected, seen, omitted = [], set(), 0
    for entry in effective_entries(course, include_candidates=False):
        if entry.status != "confirmed":
            continue
        label = " ".join(entry.label.split())
        key = normalize(label)
        if key in seen:
            continue
        seen.add(key)
        prompt = ", ".join([*(p.text for p in selected), label])
        if (not label or len(label) > 120 or len(selected) == 16 or len(prompt) > 400
                or any(unicodedata.category(c).startswith("C") for c in label)):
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

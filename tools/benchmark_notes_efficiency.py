"""Compare against source files from a specified baseline checkout; synthetic data only."""

import argparse
import importlib.util
import json
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.context.builder import RuleBasedContextBuilder
from lecture_copilot.courses.models import SavedCourse
from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument
from lecture_copilot.models import Course
from lecture_copilot.notes.course_links import link_course
from lecture_copilot.notes.models import NotesRequest
from lecture_copilot.notes.service import ExtractiveNotesService


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def speech(count, sparse=False):
    return TranscriptionResult(
        source={"filename": "synthetic.wav", "size_bytes": 1, "sha256": "a" * 64},
        engine="synthetic", model_name="synthetic", language="en", duration_seconds=300,
        inference_seconds=0, raw_text=" Cost means allocation of $2,000." * count,
        segments=[{"start_seconds": 0 if sparse else i * 300 / count,
                   "end_seconds": 1 if sparse else (i + 1) * 300 / count,
                   "text": " Cost means allocation of $2,000."} for i in range(count)],
    )


def saved_course(count, quote_size):
    source = SourceDocument(filename="synthetic.docx", source_format="docx",
                            media_type="application/octet-stream", size_bytes=1, sha256="b" * 64)
    doc = ParsedDocument(source=source, parser_name="synthetic", elements=[{
        "source_document_id": source.id, "element_index": 0, "kind": "heading",
        "text": "Cost", "locator": {"page_number": 1},
    }])
    pack = RuleBasedContextBuilder().build(Course(name="Synthetic"), [doc])
    pack.topics = [pack.topics[0].model_copy(deep=True) for _ in range(count)]
    for topic in pack.topics:
        topic.evidence[0].quote = "q" * quote_size
        topic.evidence[0].end_char = topic.evidence[0].start_char + quote_size
    now = datetime.now(UTC)
    return SavedCourse(original_pack=pack, version=1, created_at=now, updated_at=now)


def compare(before, after, repeats):
    expected = before().model_dump(mode="json")
    assert after().model_dump(mode="json") == expected, "output changed"
    samples = {"before": [], "after": []}
    for i in range(repeats):
        # Alternate order to reduce systematic timing bias; no absolute CI threshold.
        for name, fn in (("before", before), ("after", after))[::1 if i % 2 else -1]:
            start = time.perf_counter()
            result = fn()
            samples[name].append((time.perf_counter() - start) * 1000)
            assert result.model_dump(mode="json") == expected
    old, new = (statistics.median(samples[k]) for k in ("before", "after"))
    return {"before_median_ms": round(old, 3), "after_median_ms": round(new, 3),
            "speedup": round(old / new, 3), "identical_output": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    parser.add_argument("--baseline-ref", required=True)
    parser.add_argument("--repeats", type=int, default=25)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    folder = args.baseline_root / "src/lecture_copilot/notes"
    old_notes = load(folder / "service.py", "baseline_notes")
    old_links = load(folder / "course_links.py", "baseline_links")
    cases = {}
    for sparse in (False, True):
        request = NotesRequest(transcript=speech(5000, sparse), max_highlights=12)
        cases[f"5000_segments_{'sparse' if sparse else 'dense'}"] = compare(
            lambda request=request: old_notes.ExtractiveNotesService().extract(request),
            lambda request=request: ExtractiveNotesService().extract(request), args.repeats,
        )
    notes = ExtractiveNotesService().extract(NotesRequest(transcript=speech(12), max_highlights=12))
    for count, size in ((20, 20), (2000, 20), (2000, 30000)):
        course = saved_course(count, size)
        cases[f"12_excerpts_{count}_matching_entries_{size}_char_quotes"] = compare(
            lambda course=course: old_links.link_course(notes, course), lambda course=course: link_course(notes, course),
            args.repeats,
        )
    course = saved_course(2000, 20)
    for count, matched in ((1, True), (12, False)):
        transcript = speech(count)
        if not matched:
            for segment in transcript.segments:
                segment.text = " No related lecture speech."
            transcript.raw_text = "".join(s.text for s in transcript.segments)
        notes = ExtractiveNotesService().extract(NotesRequest(transcript=transcript, max_highlights=12))
        cases[f"{count}_excerpts_2000_entries_{'matching' if matched else 'unmatched'}"] = compare(
            lambda notes=notes: old_links.link_course(notes, course),
            lambda notes=notes: link_course(notes, course), args.repeats,
        )
    args.output.write_text(json.dumps({"baseline_ref": args.baseline_ref,
        "python": platform.python_version(), "platform": platform.platform(),
        "repeats": args.repeats, "clock": "perf_counter", "statistic": "median",
        "scope": "Synthetic in-process extraction/linking; excludes API validation, I/O and ASR. Not an accuracy benchmark.",
        "cases": cases}, indent=2) + "\n")
    print(args.output.read_text())


if __name__ == "__main__":
    main()

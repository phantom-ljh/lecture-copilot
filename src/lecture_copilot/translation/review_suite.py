"""Source-bound diagnostic runs; no automated semantic acceptance or invented outputs."""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.quality import review_numbers


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewUnit(Strict):
    id: str = Field(min_length=1, max_length=100)
    domain: Literal["physics", "accounting", "law", "general"]
    source_text: str = Field(min_length=1, max_length=6000)
    reference_translation: str = Field(min_length=1, max_length=10000)
    risk: str = Field(min_length=1, max_length=100)
    source_sha256: str
    review_status: Literal["pending"]

    @model_validator(mode="after")
    def bound_source(self):
        if digest(self.source_text) != self.source_sha256:
            raise ValueError("source hash mismatch")
        return self


class ReviewWindow(Strict):
    id: str = Field(min_length=1, max_length=100)
    domain: Literal["physics", "accounting", "law", "general"]
    unit_ids: list[str] = Field(min_length=5, max_length=5)
    review_status: Literal["pending"]
    model_output: None
    execution_status: Literal["not_run"]
    rubric: list[str] = Field(min_length=1, max_length=8)


class ReviewSuite(Strict):
    schema_version: Literal[1]
    provenance: str = Field(min_length=1)
    units: list[ReviewUnit] = Field(min_length=100, max_length=100)
    summary_windows: list[ReviewWindow] = Field(min_length=20, max_length=20)

    @model_validator(mode="after")
    def unique_coverage(self):
        units = {unit.id: unit for unit in self.units}
        covered = [uid for window in self.summary_windows for uid in window.unit_ids]
        if (len(units) != 100 or len({w.id for w in self.summary_windows}) != 20
                or len(set(covered)) != 100 or set(covered) != set(units)):
            raise ValueError("unique complete diagnostic coverage required")
        if any(units[uid].domain != window.domain
               for window in self.summary_windows for uid in window.unit_ids):
            raise ValueError("window domain mismatch")
        return self

    @property
    def sha256(self):
        return digest(self.model_dump_json())


def load_suite(path: Path) -> ReviewSuite:
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("suite exceeds size limit")
    return ReviewSuite.model_validate_json(path.read_bytes())


def run_suite(suite, service, journal: Path, *, budget_seconds=600):
    """Checkpoint each attempt; bound failures; never overwrite a prior journal."""
    if budget_seconds <= 0:
        raise ValueError("positive execution budget required")
    started = time.monotonic()
    consecutive_failures = 0
    with journal.open("x", encoding="utf-8") as stream:
        for unit in suite.units:
            if time.monotonic() - started >= budget_seconds or consecutive_failures >= 3:
                break
            entry = {"suite_sha256": suite.sha256, "unit_id": unit.id,
                     "source_sha256": unit.source_sha256}
            before = time.monotonic()
            try:
                result = TranslationResult.model_validate(service.translate(unit.source_text))
                if result.source_text != unit.source_text:
                    raise ValueError("provider changed diagnostic source")
                result.numeric_review = review_numbers(result.source_text, result.translated_text)
                result = TranslationResult.model_validate_json(result.model_dump_json())
                entry.update(status="completed", result=result.model_dump(mode="json"))
                consecutive_failures = 0
            except (TranslationFailed, TranslationTimeout, TranslationUnavailable) as exc:
                entry.update(status="failed", error_type=type(exc).__name__)
                consecutive_failures += 1
            entry["wall_seconds"] = time.monotonic() - before
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def build_report(suite, entries):
    units = {unit.id: unit for unit in suite.units}
    observed = {}
    for entry in entries:
        uid = entry["unit_id"]
        if (uid not in units or uid in observed or entry["suite_sha256"] != suite.sha256
                or entry["source_sha256"] != units[uid].source_sha256):
            raise ValueError("journal does not match the frozen suite")
        if entry["status"] == "completed":
            result = TranslationResult.model_validate(entry["result"])
            if result.source_text != units[uid].source_text or result.numeric_review is None:
                raise ValueError("journal output is not bound to source and review")
        elif (entry["status"] != "failed" or entry.get("error_type") not in {
                "TranslationFailed", "TranslationTimeout", "TranslationUnavailable"}
                or "result" in entry):
            raise ValueError("invalid failure receipt")
        observed[uid] = entry
    rows = [{**unit.model_dump(), "execution": observed.get(unit.id, {"status": "not_run"})}
            for unit in suite.units]
    complete = [row for row in rows if row["execution"]["status"] == "completed"]
    windows = []
    for window in suite.summary_windows:
        windows.append({**window.model_dump(), "evidence": [
            {"id": uid, "source_text": units[uid].source_text,
             "source_sha256": units[uid].source_sha256,
             "draft_reference": units[uid].reference_translation} for uid in window.unit_ids]})
    return {"suite_sha256": suite.sha256, "provenance": suite.provenance,
            "unit_count": len(rows), "completed": len(complete),
            "failed": sum(row["execution"]["status"] == "failed" for row in rows),
            "not_run": sum(row["execution"]["status"] == "not_run" for row in rows),
            "numeric_review_flags": sum(row["execution"]["result"]["numeric_review"]
                                        ["requires_review"] for row in complete),
            "human_reviewed": 0, "semantic_accuracy": None,
            "units": rows, "summary_windows": windows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    suite = load_suite(args.suite)
    from lecture_copilot.translation.warm_service import WarmTranslationService
    service = WarmTranslationService(args.model, timeout_seconds=35)
    try:
        run_suite(suite, service, args.journal)
    finally:
        service.close()
    entries = [json.loads(line) for line in args.journal.read_text().splitlines()]
    report = build_report(suite, entries)
    with args.report.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: report[key] for key in (
        "unit_count", "completed", "failed", "not_run", "numeric_review_flags")}))


def validate_context_entries(suite, entries):
    """Bind grouped outputs to exactly the same frozen sentences, without alignment claims."""
    units = {unit.id: unit for unit in suite.units}
    windows = {window.id: window for window in suite.summary_windows}
    seen = set()
    for entry in entries:
        wid = entry['window_id']
        if wid not in windows or wid in seen or entry['suite_sha256'] != suite.sha256:
            raise ValueError('context receipt does not match frozen suite')
        seen.add(wid)
        window = windows[wid]
        source = ' '.join(units[uid].source_text for uid in window.unit_ids)
        if (entry['unit_ids'] != window.unit_ids or entry['source_text'] != source
                or entry['source_sha256'] != digest(source)):
            raise ValueError('context input changed')
        if entry['status'] == 'completed':
            result = TranslationResult.model_validate(entry['result'])
            if result.source_text != source or result.numeric_review is None:
                raise ValueError('context result changed')
        elif (entry['status'] != 'failed' or entry.get('error_type') not in {
                'TranslationFailed', 'TranslationTimeout', 'TranslationUnavailable'}
                or 'result' in entry):
            raise ValueError('invalid context failure')
    return entries


if __name__ == "__main__":
    main()

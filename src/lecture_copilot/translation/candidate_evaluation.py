"""Offline paired diagnostics: preserve denominators and verify every receipt."""
import json
import math
import os
import re
import time
from pathlib import Path

from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.quality import review_numbers

ROLES = ("baseline", "candidate")
FINGERPRINT_KEYS = {"model_sha256", "tokenizer_sha256", "engine_version"}
FAILURES = (TranslationFailed, TranslationTimeout, TranslationUnavailable)


def validate_bindings(result_types, fingerprints):
    if set(result_types) != set(ROLES) or set(fingerprints) != set(ROLES):
        raise ValueError("exactly baseline and candidate bindings required")
    for role in ROLES:
        result_type = result_types[role]
        if not isinstance(result_type, type) or not issubclass(result_type, TranslationResult):
            raise TypeError("typed translation result required")
        fingerprint = fingerprints[role]
        if set(fingerprint) != FINGERPRINT_KEYS:
            raise ValueError("complete model, tokenizer and engine fingerprint required")
        if any(not isinstance(fingerprint[k], str)
               or re.fullmatch(r"[a-f0-9]{64}", fingerprint[k]) is None
               for k in ("model_sha256", "tokenizer_sha256")):
            raise ValueError("invalid model or tokenizer hash")
        if not isinstance(fingerprint["engine_version"], str) or not fingerprint[
            "engine_version"
        ].strip():
            raise ValueError("engine version required")


def _bound_result(data, unit, result_type, fingerprint):
    # Revalidate serialized data even if a caller mutated a model instance.
    if isinstance(data, TranslationResult):
        data = data.model_dump(mode="json")
    result = result_type.model_validate(data)
    if result.source_text != unit.source_text or result.numeric_review != review_numbers(
        unit.source_text, result.translated_text
    ):
        raise ValueError("result must match exact source and current numeric review")
    if any(getattr(result, key) != value for key, value in fingerprint.items()):
        raise ValueError("result fingerprint does not match pinned model")
    return result


def evaluate_pair(suite, entries, *, result_types, fingerprints, probes=()):
    """Variant presence is a selected diagnostic, never semantic accuracy."""
    validate_bindings(result_types, fingerprints)
    units = {unit.id: unit for unit in suite.units}
    observed = {role: {} for role in ROLES}
    for entry in entries:
        role, uid = entry["role"], entry["unit_id"]
        if (role not in observed or uid not in units or uid in observed[role]
                or entry["suite_sha256"] != suite.sha256
                or entry["source_sha256"] != units[uid].source_sha256):
            raise ValueError("duplicate or foreign receipt")
        wall = entry["wall_seconds"]
        if type(wall) not in (int, float) or not math.isfinite(wall) or wall < 0:
            raise ValueError("finite nonnegative wall time required")
        if entry["cold_call"] is not (uid == suite.units[0].id):
            raise ValueError("first unit must be marked as cold call")
        if entry["status"] == "completed":
            _bound_result(entry["result"], units[uid], result_types[role], fingerprints[role])
            if "error_type" in entry:
                raise ValueError("success cannot contain an error")
        elif (entry["status"] != "failed" or entry.get("error_type") not in {
                cls.__name__ for cls in FAILURES} or "result" in entry):
            raise ValueError("invalid failure receipt")
        observed[role][uid] = entry
    probes = list(probes)
    seen = set()
    for probe in probes:
        key = (probe["unit_id"], probe["concept"])
        variants = probe["target_variants"]
        if (key[0] not in units or not isinstance(key[1], str) or not key[1].strip()
                or key in seen or not isinstance(variants, list) or not variants
                or any(not isinstance(v, str) or not v.strip() for v in variants)):
            raise ValueError("unique source-bound probes with nonempty variants required")
        seen.add(key)
    reports = {}
    for role, receipts in observed.items():
        completed = [e for e in receipts.values() if e["status"] == "completed"]
        warm = sorted(e["wall_seconds"] for e in completed if not e["cold_call"])
        findings = []
        for probe in probes:
            receipt = receipts.get(probe["unit_id"])
            present = None
            if receipt is not None and receipt["status"] == "completed":
                present = any(v in receipt["result"]["translated_text"]
                              for v in probe["target_variants"])
            findings.append({**probe, "present": present})
        reports[role] = {
            "fingerprint": fingerprints[role], "completed": len(completed),
            "failed": len(receipts) - len(completed), "not_run": len(units) - len(receipts),
            "warm_samples": len(warm),
            "warm_mean_seconds": sum(warm) / len(warm) if warm else None,
            "warm_p95_seconds": warm[math.ceil(len(warm) * .95) - 1] if warm else None,
            "numeric_review_flags": sum(e["result"]["numeric_review"]["requires_review"]
                                        for e in completed),
            "probe_count": len(probes),
            "probes_present": sum(p["present"] is True for p in findings),
            "probes_unmeasured": sum(p["present"] is None for p in findings),
            "probes": findings,
        }
    return {
        "suite_sha256": suite.sha256, "unique_units": len(units), "roles": reports,
        "human_reviewed": 0, "semantic_accuracy": None,
        "policy": "selected-variant-presence-v1; first-unit-excluded-wall-time",
        "limitations": ["Selected probes are not blind semantic acceptance.",
                        "Service wall time is not browser or ASR latency.",
                        "Repeated runs do not increase unique sample count."],
    }


def run_pair(suite, services, journal: Path, *, result_types, fingerprints,
             budget_seconds=600):
    """Alternate role order, fsync each attempt, stop each role after three failures.

    Services must enforce their own per-call timeout. The overall budget is checked
    before each call; it cannot interrupt a running service. Caller owns close().
    A new journal is required: never append a rerun to evidence from another run.
    """
    validate_bindings(result_types, fingerprints)
    if set(services) != set(ROLES):
        raise ValueError("exactly two services required")
    if (type(budget_seconds) not in (int, float) or not math.isfinite(budget_seconds)
            or budget_seconds <= 0):
        raise ValueError("finite positive budget required")
    started = time.monotonic()
    failures = dict.fromkeys(ROLES, 0)
    suite_hash = suite.sha256
    with journal.open("x", encoding="utf-8") as stream:
        for index, unit in enumerate(suite.units):
            for role in ROLES if index % 2 == 0 else reversed(ROLES):
                if time.monotonic() - started >= budget_seconds:
                    return
                if failures[role] >= 3:
                    continue
                entry = {"role": role, "unit_id": unit.id, "suite_sha256": suite_hash,
                         "source_sha256": unit.source_sha256, "cold_call": index == 0}
                before = time.monotonic()
                try:
                    result = services[role].translate(unit.source_text)
                    data = result.model_dump(mode="json")
                    data["numeric_review"] = review_numbers(
                        unit.source_text, data["translated_text"]
                    ).model_dump()
                    result = _bound_result(data, unit, result_types[role], fingerprints[role])
                    entry.update(status="completed", result=result.model_dump(mode="json"))
                    failures[role] = 0
                except FAILURES as exc:
                    entry.update(status="failed", error_type=type(exc).__name__)
                    failures[role] += 1
                entry["wall_seconds"] = time.monotonic() - before
                stream.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            if all(count >= 3 for count in failures.values()):
                return

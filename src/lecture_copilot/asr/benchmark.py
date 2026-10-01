"""Offline transcript scoring; never runs an ASR provider or modifies transcripts."""

import argparse
import json
import unicodedata
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class TranscriptPair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sample_id: str = Field(min_length=1, max_length=200)
    reference: str = Field(max_length=20000)
    hypothesis: str = Field(max_length=20000)


class ErrorCounts(BaseModel):
    reference_units: int
    substitutions: int
    deletions: int
    insertions: int
    error_rate: float | None


def normalize(text: str) -> str:
    # Fixed metric policy: Unicode/case normalization, remove punctuation, collapse spaces.
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(" " if unicodedata.category(char)[0] in "PS" else char for char in text)
    return " ".join(text.split())


def errors(reference: list[str], hypothesis: list[str]) -> ErrorCounts:
    if max(len(reference), len(hypothesis)) > 2000:
        raise ValueError("at most 2000 normalized units per transcript")
    # Rolling Levenshtein rows carry operation counts, keeping memory linear.
    row = [(0, 0, index) for index in range(len(hypothesis) + 1)]
    for ref_index, ref in enumerate(reference, 1):
        new_row = [(0, ref_index, 0)]
        for hyp_index, hyp in enumerate(hypothesis, 1):
            s, d, i = row[hyp_index - 1]
            diagonal = (s + (ref != hyp), d, i)
            s, d, i = row[hyp_index]
            deletion = (s, d + 1, i)
            s, d, i = new_row[-1]
            insertion = (s, d, i + 1)
            # Equal-cost alignments prefer diagonal, then deletion, then insertion.
            new_row.append(min((diagonal, deletion, insertion), key=sum))
        row = new_row
    substitutions, deletions, insertions = row[-1]
    return ErrorCounts(
        reference_units=len(reference),
        substitutions=substitutions,
        deletions=deletions,
        insertions=insertions,
        error_rate=(substitutions + deletions + insertions) / len(reference) if reference else None,
    )


def score_pairs(pairs: list[TranscriptPair]) -> dict:
    if not 1 <= len(pairs) <= 128:
        raise ValueError("supply 1–128 transcript pairs")
    ids = [pair.sample_id for pair in pairs]
    if len(set(ids)) != len(ids):
        raise ValueError("sample IDs must be unique")
    samples = []
    work_budget = 0
    for pair in pairs:
        reference, hypothesis = normalize(pair.reference), normalize(pair.hypothesis)
        work_budget += len(reference.split()) * len(hypothesis.split()) + len(
            reference.replace(" ", "")
        ) * len(hypothesis.replace(" ", ""))
        if work_budget > 4_000_000:
            raise ValueError(
                "comparison budget exceeded; split long transcripts into smaller batches"
            )
        samples.append(
            {
                "sample_id": pair.sample_id,
                "wer": errors(reference.split(), hypothesis.split()).model_dump(),
                "cer": errors(
                    list(reference.replace(" ", "")), list(hypothesis.replace(" ", ""))
                ).model_dump(),
            }
        )
    totals = {}
    for metric in ("wer", "cer"):
        counts = {
            key: sum(sample[metric][key] for sample in samples)
            for key in ("reference_units", "substitutions", "deletions", "insertions")
        }
        denominator = counts["reference_units"]
        totals[metric] = ErrorCounts(
            **counts,
            error_rate=(counts["substitutions"] + counts["deletions"] + counts["insertions"])
            / denominator
            if denominator
            else None,
        ).model_dump()
    return {
        "schema_version": "1",
        "normalization": "nfkc-casefold-punctuation-symbols-to-space-v1",
        "sample_count": len(samples),
        "samples": samples,
        "totals": totals,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Score reference/hypothesis JSON pairs offline")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    try:
        if arguments.input.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("input exceeds 4 MiB")
        data = json.loads(arguments.input.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not 1 <= len(data) <= 128:
            raise ValueError("input must be a list of 1–128 transcript pairs")
        report = score_pairs([TranscriptPair.model_validate(item) for item in data])
        serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if arguments.output:
            arguments.output.write_text(serialized, encoding="utf-8")
        else:
            print(serialized, end="")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"benchmark failed: {exc}\n")


if __name__ == "__main__":
    main()

"""Offline, annotated presence checks. This is not a semantic translation score."""

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.translation.models import TranslationResult, text_hash
from lecture_copilot.translation.quality import review_numbers


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).replace("−", "-").casefold().split())


def contains(text: str, variant: str) -> bool:
    # ASCII boundaries prevent quantity 5 matching 50 and term cost matching costs.
    # CJK terms can occur inside longer phrases; presence does not establish correctness.
    value = normalized(variant)
    left = r"(?<![a-z0-9.+-])" if value[0].isascii() else ""
    right = (
        r"(?![0-9]|\.[0-9]| [0-9]{3}(?![0-9]))"
        if value[-1].isdigit()
        else r"(?![a-z0-9])"
        if value[-1].isascii()
        else ""
    )
    return bool(re.search(left + re.escape(value) + right, normalized(text)))


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["term", "quantity"]
    source_variants: list[str] = Field(min_length=1, max_length=8)
    target_variants: list[str] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def valid_variants(self):
        for variants in (self.source_variants, self.target_variants):
            if any(not v.strip() or len(v) > 128 for v in variants):
                raise ValueError("variants must contain 1–128 characters")
            if len({normalized(v) for v in variants}) != len(variants):
                raise ValueError("duplicate normalized variants")
        return self


class QualitySample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sample_id: str = Field(min_length=1, max_length=100)
    subject: Literal["accounting", "physics", "law", "general"]
    reference_text: str = Field(min_length=1, max_length=6000)
    source_text: str = Field(max_length=6000)
    translated_text: str = Field(max_length=30000)
    facts: list[Fact] = Field(min_length=1, max_length=16)
    translation_result: TranslationResult | None = None

    @model_validator(mode="after")
    def annotated_and_bound(self):
        if len({f.name for f in self.facts}) != len(self.facts):
            raise ValueError("fact names must be unique")
        if any(
            not any(contains(self.reference_text, v) for v in f.source_variants) for f in self.facts
        ):
            raise ValueError("every fact must occur in the reference via an approved variant")
        if self.translation_result and (
            self.translation_result.source_text != self.source_text
            or self.translation_result.translated_text != self.translated_text
        ):
            raise ValueError("saved translation must match exact observed source and target")
        for text in (self.reference_text, self.source_text, self.translated_text):
            text.encode("utf-8")
        return self


def score_samples(samples: list[QualitySample]) -> dict:
    if not 1 <= len(samples) <= 128 or len({s.sample_id for s in samples}) != len(samples):
        raise ValueError("supply 1–128 uniquely named samples")
    results = []
    source_missing = target_missing = total = 0
    for sample in samples:
        facts = []
        for fact in sample.facts:
            source_matches = [v for v in fact.source_variants if contains(sample.source_text, v)]
            target_matches = [
                v for v in fact.target_variants if contains(sample.translated_text, v)
            ]
            total += 1
            source_missing += not source_matches
            target_missing += not target_matches
            facts.append(
                {
                    "name": fact.name,
                    "kind": fact.kind,
                    "source_matches": source_matches,
                    "target_matches": target_matches,
                    "source_presence": bool(source_matches),
                    "target_presence": bool(target_matches),
                }
            )
        results.append(
            {
                "sample_id": sample.sample_id,
                "subject": sample.subject,
                "reference_text": sample.reference_text,
                "source_text": sample.source_text,
                "translated_text": sample.translated_text,
                "reference_sha256": text_hash(sample.reference_text),
                "source_sha256": text_hash(sample.source_text),
                "target_sha256": text_hash(sample.translated_text),
                "facts": facts,
                "reference_to_source_numbers": review_numbers(
                    sample.reference_text, sample.source_text, policy="arabic-decimal-presence-v1"
                ).model_dump(),
                "source_to_target_numbers": review_numbers(
                    sample.source_text, sample.translated_text, policy="arabic-decimal-presence-v1"
                ).model_dump(),
                "translation_result": sample.translation_result.model_dump(mode="json")
                if sample.translation_result
                else None,
            }
        )
    return {
        "schema_version": "1",
        "policy": "annotated-variant-presence-v1",
        "sample_count": len(samples),
        "fact_count": total,
        "source_missing_approved_variant_count": source_missing,
        "target_missing_approved_variant_count": target_missing,
        "limitations": [
            "Presence is not semantic correctness; unseen valid paraphrases can be flagged.",
            "Numeric review compares decimal surface values, not currencies, units or roles.",
            "Source pairs do not authenticate audio provenance or establish accent performance.",
        ],
        "samples": results,
    }


def main():
    parser = argparse.ArgumentParser(description="Review annotated source/translation JSON offline")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.input.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("input exceeds 4 MiB")
        raw = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(raw, list) or not 1 <= len(raw) <= 128:
            raise ValueError("input must contain 1–128 samples")
        report = score_samples([QualitySample.model_validate(item) for item in raw])
        serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(serialized, encoding="utf-8")
        else:
            print(serialized, end="")
    except (OSError, ValueError) as exc:
        # Avoid logging private input echoed by Pydantic validation errors.
        parser.exit(
            2, f"quality benchmark failed ({type(exc).__name__}); check input schema and limits\n"
        )


if __name__ == "__main__":
    main()

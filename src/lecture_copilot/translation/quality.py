"""Surface-form review only: flags never change text or establish semantic accuracy."""

import re
import unicodedata
from collections import Counter
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

# Avoid embedded identifiers, malformed comma groups, decimal fragments and scientific notation.
NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.+\-])(?<![0-9],)([+\-]?(?:[0-9]{1,3}(?:[, ][0-9]{3})+|[0-9]+)"
    r"(?:\.[0-9]+)?)(?![0-9_]|[.,][0-9]|[eE][+\-]?[0-9])"
)


class NumericReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy: Literal["arabic-decimal-presence-v1"] = "arabic-decimal-presence-v1"
    source_numbers: list[str]
    target_numbers: list[str]
    unmatched_source_numbers: list[str]
    unexpected_target_numbers: list[str]
    requires_review: bool


def numbers(text: str) -> list[str]:
    values = []
    for match in NUMBER.finditer(unicodedata.normalize("NFKC", text).replace("−", "-")):
        value = Decimal(match.group(1).replace(",", "").replace(" ", ""))
        canonical = format(value, "f")
        if "." in canonical:
            canonical = canonical.rstrip("0").rstrip(".")
        values.append("0" if value == 0 else canonical)
    return values


def review_numbers(source: str, target: str) -> NumericReview:
    source_numbers, target_numbers = numbers(source), numbers(target)
    source_counts, target_counts = Counter(source_numbers), Counter(target_numbers)
    missing = list((source_counts - target_counts).elements())
    extra = list((target_counts - source_counts).elements())
    return NumericReview(
        source_numbers=source_numbers,
        target_numbers=target_numbers,
        unmatched_source_numbers=missing,
        unexpected_target_numbers=extra,
        requires_review=bool(missing or extra),
    )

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
    policy: Literal["arabic-decimal-presence-v1", "scaled-number-presence-v2"] = "arabic-decimal-presence-v1"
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


# Keep the historical extractor above unchanged for archived receipts/reports.
SCALED_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.+\-])(?<![0-9],)(?P<percent>百分之)?"
    r"(?P<number>[+\-]?(?:[0-9]{1,3}(?:[, ][0-9]{3})+|[0-9]+)"
    r"(?:\.[0-9]+)?(?:[eE][+\-]?[0-9]{1,3})?)"
    r"(?![0-9_]|[.,][0-9]|[eE][+\-]?[0-9])"
    r"(?P<scale>\s*(?:trillion|billion|million|thousand)\b|万亿|千万|百万|亿|万)?"
    r"(?P<suffix>\s*(?:percent\b|per\s+cent\b|%))?",
    re.IGNORECASE,
)
SCALE_EXPONENTS = {
    "thousand": 3, "million": 6, "billion": 9, "trillion": 12,
    "万": 4, "百万": 6, "千万": 7, "亿": 8, "万亿": 12,
}


def scaled_numbers(text: str) -> list[str]:
    """Compare explicit numeric magnitudes; this does not validate units or meaning."""
    values = []
    normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
    for match in SCALED_NUMBER.finditer(normalized):
        value = Decimal(match["number"].replace(",", "").replace(" ", ""))
        shift = SCALE_EXPONENTS.get((match["scale"] or "").strip().lower(), 0)
        if match["percent"] or match["suffix"]:
            shift -= 2
        parts = value.as_tuple()
        # Tuple construction avoids rounding under Decimal's default precision.
        value = Decimal((parts.sign, parts.digits, parts.exponent + shift))
        canonical = format(value, "f")
        if "." in canonical:
            canonical = canonical.rstrip("0").rstrip(".")
        values.append("0" if value == 0 else canonical)
    return values


def review_numbers(
    source: str, target: str, *, policy: str = "scaled-number-presence-v2"
) -> NumericReview:
    if policy == "arabic-decimal-presence-v1":
        extract = numbers
    elif policy == "scaled-number-presence-v2":
        extract = scaled_numbers
    else:
        raise ValueError("unknown numeric review policy")
    source_numbers, target_numbers = extract(source), extract(target)
    source_counts, target_counts = Counter(source_numbers), Counter(target_numbers)
    missing = list((source_counts - target_counts).elements())
    extra = list((target_counts - source_counts).elements())
    return NumericReview(
        policy=policy,
        source_numbers=source_numbers,
        target_numbers=target_numbers,
        unmatched_source_numbers=missing,
        unexpected_target_numbers=extra,
        requires_review=bool(missing or extra),
    )

"""Narrow source-bound confusion guard; no semantic accuracy guarantee.

Only new generations are checked. Never rewrite outputs or historical receipts.
"""
import re
import unicodedata
from decimal import Decimal

from lecture_copilot.translation.quality import scaled_numbers

POLICY = 'summary-term-and-percent-confusions-v2'
# trigger, source ambiguity exclusion, expected Chinese, suspicious Chinese
RULES = (
    (r'\bdiscount\s+rates?\b', r'\bdepreciation\b', ('折现率', '貼現率', '贴现率', '折現率'), ('折旧率', '折舊率')),
    (r'\breciprocal\s+lattices?\b', r'\bunit\s+cells?\b', ('倒格子', '倒易点阵', '倒易晶格', '倒易格子', '倒晶格'), ('晶胞', '单胞', '單胞')),
    (r'\baverage\s+velocity\b', r'\bspeed\b', ('平均速度',), ('平均速率',)),
)


PERCENT_QUANTITY = re.compile(
    r'(?<![A-Za-z0-9_.,/+-])(?P<number>[+-]?\d+(?:\.\d+)?)\s*'
    r'(?P<unit>percentage\s+points?\b|percent\s+points?\b|个?百分点|個?百分點|'
    r'percent\b|per\s+cent\b|%)', re.IGNORECASE)


def percent_quantities(text):
    """Explicit decimal forms only; do not infer unstated rates or arithmetic."""
    text = unicodedata.normalize('NFKC', text).replace('−', '-')
    values = {'rate': set(), 'points': set()}
    for match in PERCENT_QUANTITY.finditer(text):
        if re.search(r'(?:不是|并非|而非|不等于|not|rather than)\s*$',
                     text[max(0, match.start() - 15):match.start()], re.IGNORECASE):
            continue
        unit = match['unit'].lower()
        kind = 'points' if 'point' in unit or '点' in unit or '點' in unit else 'rate'
        values[kind].add(Decimal(match['number']))
    for match in re.finditer(r'百分之\s*([+-]?\d+(?:\.\d+)?)(?![\d.])', text):
        values['rate'].add(Decimal(match[1]))
    return values


def validate_percent_units(text, cited_text):
    source, target = percent_quantities(cited_text), percent_quantities(text)
    for kind, opposite in (('rate', 'points'), ('points', 'rate')):
        # Multiple rates may legitimately be subtracted to form a point change.
        # Mixed source units and explicit target comparisons remain reviewable.
        if len(source[kind]) == 1 and not source[opposite]:
            value = next(iter(source[kind]))
            if value in target[opposite] and value not in target[kind]:
                raise ValueError('generated summary confuses percent and percentage points')


def validate_numeric_citation_scope(text, cited_text, uncited_text):
    """Reject a literal number borrowed solely from an uncited segment.

    This intentionally does not check arithmetic, spelled-out numbers, or facts
    absent from the whole window. It is a citation guard, not a factuality score.
    """
    if scaled_numbers(cited_text) or re.search(
            r'\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
            r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|'
            r'thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|'
            r'billion|trillion|half|quarter|double|twice|triple|quadruple)\b|[零一二三四五六七八九十百千万亿]',
            cited_text, re.IGNORECASE):
        return
    if set(scaled_numbers(text)) & set(scaled_numbers(uncited_text)):
        raise ValueError('generated summary numeric claim requires its supporting citation')


def validate_generated_terms(draft, source):
    evidence = {segment.id: segment.text for segment in source.segments}
    for point in draft.points:
        # Evaluate only cited evidence; unrelated window text cannot excuse a conflict.
        text = '\n'.join(evidence[citation] for citation in point.citations)
        validate_percent_units(point.text, text)
        uncited = '\n'.join(value for key, value in evidence.items() if key not in point.citations)
        validate_numeric_citation_scope(point.text, text, uncited)
        for trigger, ambiguous, expected, suspicious in RULES:
            if (re.search(trigger, text, re.IGNORECASE)
                    and not re.search(ambiguous, text, re.IGNORECASE)
                    and any(term in point.text for term in suspicious)
                    and not any(term in point.text for term in expected)
                    and not re.search(trigger, point.text, re.IGNORECASE)):
                raise ValueError('generated summary contains a known terminology conflict')

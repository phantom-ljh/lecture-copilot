"""Narrow source-bound confusion guard; no semantic accuracy guarantee.

Only new generations are checked. Never rewrite outputs or historical receipts.
"""
import re

POLICY = 'summary-term-confusions-v1'
# trigger, source ambiguity exclusion, expected Chinese, suspicious Chinese
RULES = (
    (r'\bdiscount\s+rates?\b', r'\bdepreciation\b', ('折现率', '貼現率', '贴现率', '折現率'), ('折旧率', '折舊率')),
    (r'\breciprocal\s+lattices?\b', r'\bunit\s+cells?\b', ('倒格子', '倒易点阵', '倒易晶格', '倒易格子', '倒晶格'), ('晶胞', '单胞', '單胞')),
)


def validate_generated_terms(draft, source):
    evidence = {segment.id: segment.text for segment in source.segments}
    for point in draft.points:
        # Evaluate only cited evidence; unrelated window text cannot excuse a conflict.
        text = '\n'.join(evidence[citation] for citation in point.citations)
        for trigger, ambiguous, expected, suspicious in RULES:
            if (re.search(trigger, text, re.IGNORECASE)
                    and not re.search(ambiguous, text, re.IGNORECASE)
                    and any(term in point.text for term in suspicious)
                    and not any(term in point.text for term in expected)
                    and not re.search(trigger, point.text, re.IGNORECASE)):
                raise ValueError('generated summary contains a known terminology conflict')

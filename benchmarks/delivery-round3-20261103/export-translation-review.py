"""Bind this round's assistant review to the unchanged historical native receipts."""
import csv
import hashlib
import html
import json
from collections import Counter
from pathlib import Path

from lecture_copilot.translation.candidate_evaluation import evaluate_pair
from lecture_copilot.translation.madlad_candidate import MadladCandidateResult
from lecture_copilot.translation.models import TranslationResult
from lecture_copilot.translation.review_suite import load_suite

folder = Path('benchmarks/delivery-round3-20261103')
archive = Path('benchmarks/round4d-20261023/paired-native.jsonl')
suite = load_suite(Path('benchmarks/round4b-20261022/review-suite.json'))
entries = [json.loads(line) for line in archive.read_text().splitlines()]
by = {(e['unit_id'], e['role']): e for e in entries}
roles = ('baseline', 'candidate')
fingerprints = {role: {key: by[suite.units[0].id, role]['result'][key]
                      for key in ('model_sha256', 'tokenizer_sha256', 'engine_version')}
                for role in roles}
assert fingerprints['baseline']['model_sha256'] == 'f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9'
assert fingerprints['candidate']['model_sha256'] == '77b9fd9ab97c1259d07089b5f854393dad81bc5fb5647d3f9a5d101c94f40daa'
verified = evaluate_pair(suite, entries, result_types={
    'baseline': TranslationResult, 'candidate': MadladCandidateResult}, fingerprints=fingerprints)
assert all(verified['roles'][r]['completed'] == 100 for r in roles)
with (folder/'translation-decisions.tsv').open() as f:
    decisions = list(csv.DictReader(f, delimiter='\t'))
assert [int(d['index']) for d in decisions] == list(range(1, 101))
items = []
for unit, decision in zip(suite.units, decisions, strict=True):
    item = {'unit_id': unit.id, 'domain': unit.domain, 'source_text': unit.source_text,
            'source_sha256': unit.source_sha256}
    for role in roles:
        assert decision[role] in ('adequate', 'wording', 'meaning_error')
        assert decision[role+'_note'].strip()
        text = by[unit.id, role]['result']['translated_text']
        item[role] = {'translated_text': text,
                      'translated_sha256': hashlib.sha256(text.encode()).hexdigest(),
                      'assessment': decision[role], 'note': decision[role+'_note']}
    items.append(item)
report = {'scope': 'assistant_semantic_review_of_archived_native_outputs',
          'native_generation_date': '2026-10-23', 'review_date': '2026-11-03',
          'archive_commit': '736874c2aff745f5b18cb32ab7fe5ea302574a13',
          'journal_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
          'suite_sha256': suite.sha256, 'unique_units': 100, 'outputs_reviewed': 200,
          'new_translation_inference': False, 'independent_human_reviews': 0,
          'semantic_acceptance_verified': False, 'fingerprints': fingerprints,
          'rubric': {'adequate': 'No material discrepancy identified in this assistant review.',
                     'wording': 'Terminology, precision or phrasing requires revision.',
                     'meaning_error': 'Meaning, quantity, condition or domain referent changed or lost.'},
          'counts': {r: dict(Counter(i[r]['assessment'] for i in items)) for r in roles},
          'limitations': 'Synthetic diagnostic English and assistant-authored references; subjective '
                         'assistant review, not blinded or independent acceptance; no accent coverage.',
          'items': items}
(folder/'translation-review.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
rows = []
for i in items:
    cells = [i['unit_id'], i['source_text']]
    for r in roles:
        cells.append(i[r]['translated_text']+'\n['+i[r]['assessment']+'] '+i[r]['note'])
    rows.append('<tr>'+''.join('<td>'+html.escape(c)+'</td>' for c in cells)+'</tr>')
page = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>100条翻译逐项复核</title><style>body{font:16px/1.6 system-ui;margin:32px;color:#172b4d}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccd4dc;padding:12px;text-align:left;vertical-align:top;white-space:pre-wrap}th{background:#edf3f7}td:first-child{width:12%}td{width:29%}</style><h1>100 条专业翻译逐项复核</h1><p>2026-11-03 助手复核；原生生成于 2026-10-23。200份输出、100个合成单元，不是200个独立样本；未经独立人工验收。</p><p>'+html.escape(json.dumps(report['counts'],ensure_ascii=False))+'</p><table><thead><tr><th>单元</th><th>英文</th><th>OPUS 基线</th><th>MADLAD 候选</th></tr></thead><tbody>'+''.join(rows)+'</tbody></table></html>'
(folder/'translation-review.html').write_text(page)
print(json.dumps(report['counts']))

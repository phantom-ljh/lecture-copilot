"""Revalidate raw native summaries without rewriting the original receipts."""
import csv
import hashlib
import html
import json
from collections import Counter
from pathlib import Path

from lecture_copilot.summaries.models import SummaryDraft, SummaryInput, validate_draft, validate_generated_language
from lecture_copilot.summaries.quality import POLICY, validate_generated_terms

folder=Path('benchmarks/delivery-round3-20261103')
run=folder/'qwen3-bounded-batch-run/responses'
events=[json.loads(line) for line in (run/'events.jsonl').read_text().splitlines()]
starts={r['case_id']:r for r in events if r['event']=='started'}
finishes={r['case_id']:r for r in events if r['event']=='finished'}
assert len(starts)==len(finishes)==20 and len(events)==40
with (folder/'summary-decisions.tsv').open() as stream:
 decisions=list(csv.DictReader(stream,delimiter='\t'))
assert len(decisions)==20 and {d['case_id'] for d in decisions}==set(starts)
items=[]
for d in decisions:
 start=starts[d['case_id']]; finish=finishes[d['case_id']]
 source=SummaryInput.model_validate(start['source'])
 assert source.sha256==start['input_sha256']==finish['result']['input_sha256']
 assert finish['result']['request_sha256']==start['request_sha256']
 path=run/f"{start['index']:02}-raw.json"; content=path.read_bytes(); raw=json.loads(content)
 assert raw['choices'][0]['finish_reason']=='stop'
 draft=SummaryDraft.model_validate_json(raw['choices'][0]['message']['content'])
 assert draft.model_dump()==finish['result']['draft']
 validate_draft(draft,source);validate_generated_language(draft)
 accepted=True;reason=None
 try:validate_generated_terms(draft,source)
 except ValueError as error:accepted=False;reason=str(error)
 items.append({**d,'input_sha256':source.sha256,'request_sha256':start['request_sha256'],
               'source_sentences':[s.text for s in source.segments],
               'raw_sha256':hashlib.sha256(content).hexdigest(),'draft':draft.model_dump(),
               'original_execution_status':finish['status'],'final_guard_accepted':accepted,
               'final_guard_reason':reason})
report={'scope':'assistant_semantic_and_citation_review_of_20_new_native_summaries',
        'reviewer':'assistant','independent_human_reviews':0,'synthetic_source_windows':20,
        'semantic_acceptance_verified':False,'final_guard_policy':POLICY,
        'final_guard_replay_is_new_inference':False,
        'original_generation_note':'All 20 used the percent-explicit prompt. Velocity and numeric-citation guards were finalized after generation; original receipts remain unchanged.',
        'counts':dict(Counter(i['assessment'] for i in items)),
        'final_guard_accepted':sum(i['final_guard_accepted'] for i in items),'items':items}
(folder/'summary-review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
rows=[]
for i in items:
 source='\n'.join(f'0:{n} {s}' for n,s in enumerate(i['source_sentences']))
 target='\n'.join(p['text']+' ['+', '.join(p['citations'])+']' for p in i['draft']['points'])
 cells=[i['case_id'],source,target,i['assessment']+': '+i['note']+'\n最终规则: '+str(i['final_guard_accepted'])]
 rows.append('<tr>'+''.join('<td>'+html.escape(c)+'</td>' for c in cells)+'</tr>')
(folder/'summary-review.html').write_text('<!doctype html><meta charset="utf-8"><title>20窗摘要复核</title><style>body{font:16px/1.6 system-ui;margin:28px}table{border-collapse:collapse}td,th{padding:12px;border:1px solid #ccd4dc;vertical-align:top;text-align:left;white-space:pre-wrap}</style><h1>20窗新原生摘要逐项复核</h1><p>助手复核，非独立人工验收。保护规则重放不是新模型推理。</p><table><tr><th>窗口</th><th>英文证据</th><th>原始摘要与引用</th><th>评价</th></tr>'+''.join(rows)+'</table>')
print(json.dumps({'counts':report['counts'],'final_guard_accepted':report['final_guard_accepted']}))

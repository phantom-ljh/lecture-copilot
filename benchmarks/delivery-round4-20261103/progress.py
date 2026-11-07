"""Read-only summary of durable endurance evidence; never infer a pass from time alone."""
import json
from collections import Counter
from pathlib import Path

folder=Path(__file__).resolve().parent
for name in ('hour-1','hour-2-recovery'):
 final=folder/f'{name}.json'; checkpoint=folder/f'{name}.checkpoint.json'
 if not (final.exists() or checkpoint.exists()):continue
 r=json.loads((final if final.exists() else checkpoint).read_text())
 print(json.dumps({'run':name,'status':r['status'],'source_seconds':r.get('last_replay_tick_seconds',0),
     'formal':dict(Counter(i['status'] for i in r['items'] if i['kind']=='formal')),
     'preview':dict(Counter(i['status'] for i in r['items'] if i['kind']=='preview')),
     'maximum_pending':r.get('maximum_pending_formal_chunks'),
     'archived_chunks_verified':r.get('archived_chunks_verified'),
     'reopen_verified':r.get('reopen_after_server_restart_verified'),
     'error_type':r.get('error_type')}))

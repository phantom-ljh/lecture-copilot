"""Two sequential real-time one-hour native HTTP runs; no fast replay or model fallback."""
import json
import subprocess
import sys
import time
from pathlib import Path

out=Path('benchmarks/delivery-round4-20261103')
assets=Path('/tmp/lecture-round4-native')
assert json.loads((out/'acquisition.json').read_text())['status']=='completed'
assert json.loads((out/'recovery-native-smoke.json').read_text())['status']=='completed'
common=['--audio',str(assets/'one-hour.wav'),'--asr-model',str(assets/'models/faster-whisper-small'),
        '--translation-model',str(assets/'models/opus-mt-en-zh'),
        '--captions',str(assets/'public-corpus/mit-804-lecture2/captions.vtt'),
        '--caption-source','benchmarks/public-caption-sources/mit-804-lecture2.json',
        '--seconds','3600','--verify-reopen']
plan={'sequential':True,'paced_wall_clock':True,'runs':2,'seconds_per_run':3600,
      'unique_source_seconds':3600,'same_source_repeated':True,
      'source_id':'mit-804-s13-lecture2','physical_microphone':False,'browser_display':False,
      'summary_enabled':False,'profile':'native fallback formal small + OPUS; optional small preview enabled; no new model promotion',
      'commands':[]}
for name,extra in [('hour-1',[]),('hour-2-recovery',['--recovery-faults'])]:
 command=[sys.executable,'tools/measure_native_resources.py','--timeout','3900','--interval','2',
          '--output',str(out/f'{name}-resources.json'),'--',sys.executable,'-m','tools.benchmark_live_capture',
          *common,*extra,'--output',str(out/f'{name}.json')]
 plan['commands'].append(command)
(out/'endurance-plan.json').write_text(json.dumps(plan,indent=2)+'\n')
results=[]
for command in plan['commands']:
 name=Path(command[-1]).stem
 at=time.monotonic()
 with (out/f'{name}-stdout.log').open('x') as stream:
  result=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT)
 results.append({'run':name,'exit_code':result.returncode,'wall_seconds':time.monotonic()-at})
 (out/'endurance-status.json').write_text(json.dumps(results,indent=2)+'\n')
 print(json.dumps(results[-1]),flush=True)
 if result.returncode:
  raise SystemExit(result.returncode)

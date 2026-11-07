import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from tools.run_public_native_benchmark import acquire
root=Path('/tmp/lecture-round7-native');out=Path('benchmarks/delivery-round7-20261104/acquisition.json')
m=json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture2-acquisition.json').read_text());s=json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture2.json').read_text())
def one(f):
 p=f['path']
 if p.startswith('models/'):
  k='asr' if 'faster-whisper' in p else 'translation';url=f"https://huggingface.co/{m['models'][k+'_repo']}/resolve/{m['models'][k+'_revision']}/{Path(p).name}"
 else: url=s['media_url'] if p.endswith('.mp4') else s['captions_url']
 try: return {**f,'status':acquire(url,root/p,f['sha256'],f['bytes'])}
 except Exception as e: return {**f,'status':'failed','error':type(e).__name__}
r={'status':'incomplete','files':[]}
with ThreadPoolExecutor(max_workers=3) as pool:
 for f in pool.map(one,m['files']):
  r['files'].append(f);out.write_text(json.dumps(r,indent=2)+'\n')
if any(f['status']=='failed' for f in r['files']):
 r['status']='failed';out.write_text(json.dumps(r,indent=2)+'\n');raise SystemExit(2)
subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(root/'public-corpus/mit-804-lecture2/video.mp4'),'-t','3600','-ar','16000','-ac','1','-c:a','pcm_s16le',str(root/'one-hour.wav')],check=True,timeout=90)
r['status']='completed';out.write_text(json.dumps(r,indent=2)+'\n')

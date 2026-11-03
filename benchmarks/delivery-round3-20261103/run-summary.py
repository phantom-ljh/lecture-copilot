"""Reproduce the pinned candidate run; every invocation requires a new output directory."""
import hashlib,http.client,importlib.metadata,json,os,subprocess,sys,time
from pathlib import Path
root=Path.cwd();folder=root/'benchmarks/delivery-round3-20261103';assets=Path('/tmp/lecture-round3-summary')
model=assets/'model.gguf';expected='3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597'
with model.open('rb') as handle:actual=hashlib.file_digest(handle,'sha256').hexdigest()
if actual!=expected:raise ValueError('candidate weight hash mismatch')
runtime=root/'.venv/bin/python'
version=subprocess.check_output([str(runtime),'-c','import importlib.metadata;print(importlib.metadata.version("llama-cpp-python"))'],text=True).strip()
if version!='0.3.36':raise ValueError('runtime mismatch')
mode=sys.argv[1] if len(sys.argv)>1 else 'bounded-batch'
if mode not in {'short','long','resources','bounded-batch'}:raise ValueError('unknown mode')
output=folder/{'short':'qwen3-run','long':'qwen3-long-run','resources':'qwen3-resource-run','bounded-batch':'qwen3-bounded-batch-run'}[mode];output.mkdir(exist_ok=False)
metrics=output/'self-metrics.json'
cmd=[str(runtime),str(root/'tools/summary_runtime_metrics.py'),str(metrics),'--model',str(model),'--model_alias','lecture-local','--host','127.0.0.1','--port','8088','--n_gpu_layers','0','--n_threads','2','--n_threads_batch','2','--n_ctx','8192']
if mode=='bounded-batch':cmd.extend(['--n_batch','128','--n_ubatch','128'])
plan={'model_sha256':actual,'runtime_version':version,'command':cmd,'server_rss_only':True,'sample_interval_seconds':0.2,'process_rss_limit_kib':6*1024*1024,'container_memory_limit_bytes':Path('/sys/fs/cgroup/memory.max').read_text().strip(),'cpu_quota':Path('/sys/fs/cgroup/cpu.max').read_text().strip()}
(output/'launch.json').write_text(json.dumps(plan,indent=2)+'\n')
started=time.monotonic();peak_rss=peak_hwm=0;ready=False;runner=None;status='starting';samples=0
with (output/'server.log.txt').open('x') as log:
 server=subprocess.Popen(cmd,stdout=log,stderr=log)
 try:
  def sample():
   global peak_rss,peak_hwm,samples
   try:
    values=json.loads(metrics.read_text())
    if not values.get('valid'):raise ValueError('invalid in-process resource measurement')
    peak_rss=max(peak_rss,values['peak_sampled_rss_kib']);peak_hwm=max(peak_hwm,values['vm_hwm_kib']);samples+=1
    if peak_rss>6*1024*1024:raise MemoryError('server RSS diagnostic budget exceeded')
   except FileNotFoundError:pass
  while time.monotonic()-started<45:
   sample()
   if server.poll() is not None:raise RuntimeError('server exited before readiness')
   try:
    c=http.client.HTTPConnection('127.0.0.1',8088,timeout=1);c.request('GET','/v1/models');r=c.getresponse();r.read();c.close()
    if r.status==200:ready=True;break
   except OSError:pass
   time.sleep(.2)
  if not ready:raise TimeoutError('server readiness budget')
  ready_seconds=time.monotonic()-started
  runner=subprocess.Popen([str(root/'.venv/bin/python'),str(root/'tools/benchmark_summary_native.py'),'--suite',str(folder/('suite.json' if mode=='short' else 'summary-suite.json')),'--output',str(output/'responses'),'--endpoint','http://127.0.0.1:8088/v1/chat/completions','--timeout','60','--budget','900'])
  while runner.poll() is None:
   sample()
   if server.poll() is not None:raise RuntimeError('server exited during benchmark')
   if time.monotonic()-started>960:raise TimeoutError('controller budget exceeded')
   time.sleep(.2)
  sample()
  if runner.returncode:raise RuntimeError('benchmark process failed')
  status='completed'
 except Exception as exc:
  status=type(exc).__name__
  raise
 finally:
  if runner is not None and runner.poll() is None:
   runner.terminate()
   try:runner.wait(timeout=10)
   except subprocess.TimeoutExpired:runner.kill();runner.wait(timeout=5)
  server.terminate()
  try:server.wait(timeout=10)
  except subprocess.TimeoutExpired:server.kill();server.wait(timeout=5)
  receipt=dict(measurement='in-process /proc/self/status',status=status,ready=ready,ready_seconds=locals().get('ready_seconds'),elapsed_seconds=time.monotonic()-started,peak_sampled_server_rss_kib=peak_rss,server_vm_hwm_kib=peak_hwm,samples=samples,server_returncode=server.returncode,runner_returncode=runner.returncode if runner else None,note='Server process RSS only, excludes other application models, system and filesystem cache; not a hosting capacity guarantee')
  with (output/'resources.json').open('x') as f:json.dump(receipt,f,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())

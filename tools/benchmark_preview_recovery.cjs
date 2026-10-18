"use strict";
// Actual browser scheduling code, virtual time and synthetic source-bound replies.
// Historical model durations are inputs, not a new native performance measurement.
const fs=require('node:fs'),{createHash}=require('node:crypto');
const {Clock,flush,item,result,Preview,real,busy}=require('../tests/js/preview_busy_recovery.cjs');
function distribution(values) {
  const s=values.toSorted((a,b)=>a-b);
  return {count:s.length,mean:s.length?s.reduce((a,b)=>a+b,0)/s.length:null,
    p95:s.length?s[Math.ceil(s.length*.95)-1]:null,max:s.length?s.at(-1):null};
}
async function replay(source,hinted,maxRetries=1) {
  if(![1,2].includes(maxRetries))throw new Error('bounded diagnostic retry count required');
  let Client=Preview;
  if(maxRetries===2){
    const code=fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8');
    if(code.split('busyRetries < 1').length!==2)throw new Error('diagnostic source profile changed');
    const scope={};new Function('window',code.replace('busyRetries < 1','busyRetries < 2'))(scope);
    Client=scope.LectureClassroomPreviewClient;
  }
  const clock=new Clock();clock.install();
  let active=false,attempts=0,rejections=0,accepted=0,aborted=0;
  const updates=[],states=[];
  const formal=source.items.filter(i=>i.kind==='formal'&&i.status==='completed');
  const windows=new Map(source.items.filter(i=>i.kind==='preview'&&i.status==='completed').map(i=>[i.end_seconds,i]));
  const fallback=source.preview_latency_seconds.bilingual_completed_seconds.mean;
  const intervals=formal.map(i=>({start:1000*(i.end_seconds+i.queue_and_upload_wait_seconds),
    end:1000*(i.end_seconds+i.queue_and_upload_wait_seconds+i.bilingual_request_seconds),sequence:i.sequence}));
  global.fetch=async(url,o)=>{
    attempts++;
    if(active||intervals.some(i=>i.start<=clock.now&&clock.now<i.end)){rejections++;return busy(hinted?'1':null);}
    active=true;accepted++;
    const end=Number(new URL(url).searchParams.get('start_sample'))/16000+(o.body.size-44)/32000;
    const duration=1000*(windows.get(end)?.bilingual_completed_seconds??fallback);
    return new Promise((resolve,reject)=>{
      const abort=()=>{aborted++;reject(new DOMException('covered','AbortError'));};
      o.signal.addEventListener('abort',abort,{once:true});
      clock.set(async()=>{
        active=false;o.signal.removeEventListener('abort',abort);
        if(!o.signal.aborted)resolve(Response.json(await result(url,o)));
      },duration);
    });
  };
  const p=new Client('/api/v1/audio/preview',true,s=>{
    states.push(s.status);if(s.status==='completed')updates.push({arrival_seconds:clock.now/1000,
      audio_end_seconds:(s.value.start_sample+s.value.sample_count)/16000});
  },false,true,hinted);
  try {
    for(const interval of intervals)clock.set(()=>p.confirm((interval.sequence+1)*240000),interval.end);
    for(let end=3;end<=source.unique_audio_seconds;end+=3)clock.set(()=>{
      const start=Math.max(0,end-9);void p.submit(item((end-start)*16000,start*16000));
    },end*1000);
    await clock.advance((source.unique_audio_seconds+35)*1000);await flush();p.cancel();
    if(clock.timers.size!==0||p.inFlight)throw new Error('controller did not drain');
    const gaps=updates.slice(1).map((u,i)=>u.arrival_seconds-updates[i].arrival_seconds);
    return {policy:hinted?(maxRetries===1?'bounded_busy_recovery':'rejected_two_retry_diagnostic'):'previous_no_retry',
      max_busy_retries:hinted?maxRetries:0,
      clock:'virtual',native_inference_measured:false,planned_input_windows:source.unique_audio_seconds/3,
      http_attempts:attempts,server_busy_responses:rejections,synthetic_jobs_accepted:accepted,
      requests_aborted_by_formal_confirmation:aborted,completed_preview_updates:updates.length,
      terminal_unavailable_states:states.filter(s=>s==='unavailable').length,
      successful_update_gap_seconds:distribution(gaps),updates};
  } finally {p.cancel();Object.assign(global,real);}
}
async function main() {
  const [sourcePath,output]=process.argv.slice(2);
  if(!sourcePath||!output||fs.existsSync(output))throw new Error('provide source and new output paths');
  const bytes=fs.readFileSync(sourcePath),source=JSON.parse(bytes);
  if(source.status!=='completed'||source.unique_audio_seconds!==300)throw new Error('require completed bounded trace');
  const report={schema_version:'1',scope:'controlled_browser_client_trace_replay',
    source_trace_sha256:createHash('sha256').update(bytes).digest('hex'),
    client_sha256:createHash('sha256').update(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js')).digest('hex'),
    actual_native_inference_measured:false,actual_browser_measured:false,network_latency_measured:false,
    recognition_accuracy_measured:false,accuracy_improvement_verified:false,
    notes:['Actual browser client with latestOnly=true; synthetic replies and virtual time.',
      'Formal occupied intervals use prior HTTP start/end, conservatively including small interstage gaps.',
      'Known successful-window bilingual durations are replayed; unobserved windows use their mean.',
      'Formal durations are fixed inputs; this cannot measure new CPU contention or formal slowdown.',
      'No optional incremental upload or word agreement; covered previews abort, active synthetic work still drains.',
      'This does not reproduce the earlier Python no-queue controller: all arms exercise actual latest-only browser scheduling.',
      'Two-retry diagnostic changes only the bounded retry-count constant in memory; production source remains one retry.'],
    trials:[await replay(source,false),await replay(source,true),await replay(source,true,2)]};
  fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n',{flag:'wx'});
  console.log(JSON.stringify(report.trials.map(({updates,...summary})=>summary),null,2));
}
if(require.main===module)main().catch(e=>{console.error(e);process.exitCode=1;});
module.exports={replay};

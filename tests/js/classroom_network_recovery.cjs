'use strict';
// Controlled faults exercise production clients; all speech/model data are fixtures.
const assert = require('node:assert/strict'), fs = require('node:fs');
const {webcrypto} = require('node:crypto');
global.crypto ??= webcrypto;
global.window = {}; global.location = {href:'https://classroom.example/', origin:'https://classroom.example'};
const live = require('../../src/lecture_copilot/web/classroom-live-client.js');
const summaries = require('../../src/lecture_copilot/web/classroom-summary-client.js');
new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js', 'utf8'))();
const Preview = window.LectureClassroomPreviewClient;
const original = {setTimeout, clearTimeout, performance};
const flush = async () => { for (let i=0;i<8;i++) await new Promise(setImmediate); };
async function until(check) { for(let i=0;i<500;i++){if(check())return;await new Promise(resolve=>original.setTimeout(resolve,1));await flush();}throw Error('condition did not settle'); }
class Clock {
  now=0; next=0; jobs=new Map();
  install() {
    global.setTimeout=(fn,ms)=>{const id=++this.next;this.jobs.set(id,{at:this.now+ms,fn});return id;};
    global.clearTimeout=id=>this.jobs.delete(id);
    global.performance={now:()=>this.now};
  }
  async tick(ms) {
    const end=this.now+ms;
    for(let n=0;n<100;n++) {
      const due=[...this.jobs].filter(([,x])=>x.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];
      if(!due){this.now=end;await flush();return;}
      this.now=due[1].at;this.jobs.delete(due[0]);due[1].fn();await flush();
    }
    throw Error('unbounded timer loop');
  }
  restore(){Object.assign(global,original);}
}
const id='3eebc413-c5e8-4f84-8c47-2d46ac8a71e3', hash='a'.repeat(64);
const config={captures_url:'https://classroom.example/api/v1/captures',asr_timeout_seconds:180,summary_timeout_seconds:60};
function record(count=1) {return {capture_id:id,sample_rate:16000,state:'completed',chunk_count:count,total_samples:count*480000,
  live_plan:{policy:'committed-live-v1',language:'en',decoding_hints_sha256:null,translate_chinese:false,summarize_chinese:false},decoding_hints:null,
  chunks:Array.from({length:count},(_,sequence)=>({sequence,start_sample:sequence*480000,sample_count:480000,size_bytes:960044,sha256:hash}))};}
function receipt(sequence=0){return {capture_id:id,sequence,requested_language:'en',result_sha256:hash,start_sample:sequence*480000,sample_count:480000,
  result:{source:{sha256:hash,size_bytes:960044,filename:`classroom-${id}-${String(sequence).padStart(3,'0')}.wav`},engine:'synthetic',model_name:'fixture',language:'en',course:null,corrected_text:null,sample_rate:16000,channels:1,duration_seconds:30,inference_seconds:0,raw_text:'original',segments:[{start_seconds:0,end_seconds:1,text:'original'}]}};}
function api(fault) {
  const saved=new Set(), calls=[];
  return {saved,calls,fetch:async(url,options={})=>{
    calls.push({url,method:options.method??'GET'});
    if(fault){const response=await fault(url,options,saved,calls);if(response)return response;}
    if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:1,completed:[...saved].map(sequence=>({sequence,source_sha256:hash,result_sha256:hash}))});
    const sequence=Number(url.match(/chunks\/(\d+)/)?.[1]??0);
    if(options.method==='POST')saved.add(sequence);
    return Response.json(receipt(sequence));
  }};
}
const sha=async bytes=>Buffer.from(await crypto.subtle.digest('SHA-256',bytes)).toString('hex');
const item=(count=48000)=>({start_sample:0,sample_count:count,blob:new Blob([new Uint8Array(44+count*2)])});
async function frames(url,options){
  const count=(options.body.size-44)/2,text='source-bound English';
  const first={scope:'provisional-caption-v1',stable:false,start_sample:Number(new URL(url).searchParams.get('start_sample')),sample_count:count,
    transcription:{source:{filename:'preview.wav',size_bytes:options.body.size,sha256:await sha(await options.body.arrayBuffer())},duration_seconds:count/16000,language:'en',raw_text:text,segments:[{start_seconds:0,end_seconds:1,text}],corrected_text:null},translation_status:'not_requested',translation:null};
  const final=structuredClone(first);final.translation_status='completed';
  final.translation={source_text:text,source_sha256:await sha(new TextEncoder().encode(text)),translated_text:'中文',chunks:[{source_text:text,translated_text:'中文'}]};
  return [{event:'transcript',value:first},{event:'completed',value:final}];
}
const encode=part=>new TextEncoder().encode(JSON.stringify(part)+'\n');
function stream(parts,signal,delay,fail=false) {
  return new Response(new ReadableStream({start(c){
    c.enqueue(encode(parts[0]));
    const timer=setTimeout(()=>{if(fail)c.error(new TypeError('connection reset'));else{c.enqueue(encode(parts[1]));c.close();}},delay);
    signal.addEventListener('abort',()=>{clearTimeout(timer);c.error(signal.reason);},{once:true});
  }}),{headers:{'Content-Type':'application/x-ndjson'}});
}
let passed=0;const studies=[];
async function test(name,run){const clock=new Clock();clock.install();try{await run(clock);passed++;console.log(name);}finally{clock.restore();}}
(async()=>{
  for(const kind of ['fetch','body','timeout'])await test(`formal ${kind} interruption recovers saved progress without new chunks`,async clock=>{
    let lost=false;
    const server=api((url,o,saved)=>{
      if(o.method==='POST'&&!lost){lost=true;saved.add(0);
        if(kind==='body')return new Response(new ReadableStream({start(c){c.error(new TypeError('socket reset'));}}),{headers:{'Content-Type':'application/json'}});
        if(kind==='timeout')throw new DOMException('deadline','TimeoutError');
        throw new TypeError('fetch failed');
      }
    });global.fetch=server.fetch;
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();
    assert.equal(p.failed,true);assert.equal(p.networkFailure,true);assert.equal(p.recoveries,0);
    await clock.tick(999);assert.equal(p.recoveries,0);
    await clock.tick(1);await until(()=>!p.running);
    assert.equal(p.failed,false);assert.equal(p.transcripts,1);assert.equal(p.recoveries,1);
    assert.equal(server.calls.filter(c=>c.method==='POST').length,1);p.cancel();
  });
  await test('persistent disconnect bounded to two backoff recoveries',async clock=>{
    let calls=0;global.fetch=async()=>{calls++;throw new TypeError('offline');};
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();
    await clock.tick(1000);assert.equal(calls,2);await clock.tick(2000);assert.equal(calls,3);
    await clock.tick(60000);assert.equal(calls,3);assert.equal(p.recoveries,2);assert.equal(p.failed,true);p.cancel();
  });
  await test('cancel removes scheduled reconnect',async clock=>{
    let calls=0;global.fetch=async()=>{calls++;throw new TypeError('offline');};
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();p.cancel();
    await clock.tick(60000);assert.equal(calls,1);assert.equal(p.recoveryTimer,null);
  });
  await test('new committed chunk clears reconnect timer without duplicate pump',async clock=>{
    let failed=false;
    const server=api((url,o,saved)=>{
      if(!failed){failed=true;throw new TypeError('offline');}
      if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:2,completed:[...saved].map(sequence=>({sequence,source_sha256:hash,result_sha256:hash}))});
    });global.fetch=server.fetch;
    const first=record();first.state='open';const p=new live.Pipeline(config,first,()=>{});await p.pump();
    const next=record(2);next.state='open';p.update(next);await until(()=>!p.running);
    assert.equal(p.failed,false);assert.equal(p.transcripts,2);assert.equal(p.recoveries,1);
    const count=server.calls.length;await clock.tick(60000);assert.equal(server.calls.length,count);p.cancel();
  });
  for(const damage of ['422','wrong-source','invalid-json','validation-typeerror'])await test(`no auto recovery for ${damage}`,async clock=>{
    const server=api((url,o)=>{
      if(damage==='validation-typeerror')return Response.json(null);
      if(o.method!=='POST')return;
      if(damage==='422')return Response.json({}, {status:422});
      if(damage==='invalid-json')return new Response('{', {headers:{'Content-Type':'application/json'}});
      const value=receipt();value.result.source.sha256='b'.repeat(64);return Response.json(value);
    });global.fetch=server.fetch;
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();const count=server.calls.length;
    assert.equal(p.failed,true);assert.equal(p.networkFailure,false);await clock.tick(60000);
    assert.equal(server.calls.length,count);p.cancel();
  });
  for(const delay of [50,4500])await test(`valid Chinese survives ${delay}ms completion jitter`,async clock=>{
    const states=[];global.fetch=async(url,o)=>stream(await frames(url,o),o.signal,delay);
    const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s)),flight=p.submit(item());
    await until(()=>states.some(s=>s.status==='translating'));await clock.tick(delay);await flight;
    assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.translation.translated_text,'中文');p.cancel();
  });
  for(const fault of ['stall','reset'])await test(`preview ${fault} retains verified English and frees newest window`,async clock=>{
    const states=[];let calls=0;
    global.fetch=async(url,o)=>++calls===1?stream(await frames(url,o),o.signal,fault==='stall'?60000:100,true)
      :new Response((await frames(url,o)).map(x=>JSON.stringify(x)+'\n').join(''),{headers:{'Content-Type':'application/x-ndjson'}});
    const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),false,true),flight=p.submit(item());
    await until(()=>states.some(s=>s.status==='translating'));
    if(fault==='stall')await clock.tick(4500);
    await p.submit(item(96000));await clock.tick(fault==='stall'?500:100);await flight;
    await until(()=>states.some(s=>s.status==='completed'));
    const partial=states.find(s=>s.status==='partial');assert.ok(partial);assert.equal(partial.value.translation,null);
    assert.equal(partial.value.transcription.raw_text,'source-bound English');assert.equal(calls,2);
    assert.equal(states.at(-1).value.sample_count,96000);p.cancel();
  });
  await test('no first frame retains thirty-second hard deadline',async clock=>{
    let signal;global.fetch=async(url,o)=>{signal=o.signal;return new Promise((_,reject)=>o.signal.addEventListener('abort',()=>reject(o.signal.reason)));};
    const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s)),flight=p.submit(item());
    await until(()=>signal);await clock.tick(29999);assert.equal(p.inFlight,true);
    await clock.tick(1);await flight;assert.equal(p.inFlight,false);assert.equal(states.at(-1).status,'unavailable');p.cancel();
  });
  for(const action of ['cancel','confirm'])await test(`${action} suppresses partial English after abort`,async clock=>{
    const states=[];global.fetch=async(url,o)=>stream(await frames(url,o),o.signal,60000);
    const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s)),flight=p.submit(item());
    await until(()=>states.some(s=>s.status==='translating'));if(action==='cancel')p.cancel();else p.confirm(48000);
    await flight;await clock.tick(60000);assert.equal(states.some(s=>s.status==='partial'),false);
    assert.equal(states.at(-1).status,action==='cancel'?'stopped':'confirmed');p.cancel();
  });
  await test('one-hour audio timeline survives six separated lost acknowledgements',async clock=>{
    let current=1;const outages=new Set([5,25,45,65,85,105]),lost=new Set(),posts=new Map();
    const server=api((url,o,saved)=>{
      if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:current,completed:[...saved].map(sequence=>({sequence,source_sha256:hash,result_sha256:hash}))});
      if(o.method==='POST'){
        const sequence=Number(url.match(/chunks\/(\d+)/)[1]);posts.set(sequence,(posts.get(sequence)??0)+1);
        if(outages.has(sequence)&&!lost.has(sequence)){lost.add(sequence);saved.add(sequence);throw new TypeError('lost acknowledgement');}
      }
    });global.fetch=server.fetch;
    const first=record();first.state='open';const p=new live.Pipeline(config,first,()=>{});await p.pump();
    for(current=2;current<=120;current++){
      const next=record(current);next.state='open';p.update(next);await until(()=>!p.running);
      if(p.failed){await clock.tick(3000);await until(()=>!p.running);}
      assert.equal(p.failed,false,`stuck after ${lost.size} separate outages at chunk ${current}`);
    }
    const final=record(120);p.update(final);await until(()=>!p.running);
    assert.equal(p.transcripts,120);assert.equal(p.recoveries,6);assert.equal(lost.size,6);
    assert.equal(posts.size,120);assert.ok([...posts.values()].every(n=>n===1));assert.equal(p.closed,true);
    assert.equal(p.report().automatic_network_recoveries,6);assert.equal(p.report().consecutive_network_recoveries,0);
    studies.push({case:'one_hour_audio_timeline_six_outages',audio_timeline_seconds:3600,formal_chunks:120,
      simulated_outages:lost.size,recovered_outages:p.networkRecoveries,formal_posts:posts.size,duplicate_posts:0,
      final_capture_closed:p.closed,source_validation_passed:true});p.cancel();
  });
  await test('successful progress alone cannot rearm a failing receipt connection',async clock=>{
    let rawReads=0;
    const server=api(url=>{if(!url.includes('/transcripts?')){rawReads++;throw new TypeError('receipt socket reset');}});
    server.saved.add(0);global.fetch=server.fetch;
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();
    await clock.tick(1000);await clock.tick(2000);await clock.tick(60000);
    assert.equal(rawReads,3);assert.equal(p.failed,true);assert.equal(p.networkRecoveryAttempts,2);
    assert.equal(p.networkRecoveries,2);p.cancel();
  });
  await test('network recoveries do not consume the service error recovery budget',async clock=>{
    let current=1,serviceFailed=false;const lost=new Set();
    const server=api((url,o,saved)=>{
      if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:current,completed:[...saved].map(sequence=>({sequence,source_sha256:hash,result_sha256:hash}))});
      if(o.method==='POST'){
        const sequence=Number(url.match(/chunks\/(\d+)/)[1]);
        if(sequence<3&&!lost.has(sequence)){lost.add(sequence);saved.add(sequence);throw new TypeError('lost ack');}
        if(sequence===3&&!serviceFailed){serviceFailed=true;return Response.json({}, {status:502});}
      }
    });global.fetch=server.fetch;
    const first=record();first.state='open';const p=new live.Pipeline(config,first,()=>{});
    for(current=1;current<=3;current++){
      if(current===1)await p.pump();else{const next=record(current);next.state='open';p.update(next);await until(()=>!p.running);}
      await clock.tick(1000);await until(()=>!p.running);assert.equal(p.failed,false);
    }
    current=4;const fourth=record(4);fourth.state='open';p.update(fourth);await until(()=>!p.running);
    assert.equal(p.failed,true);assert.equal(p.networkFailure,false);
    current=5;const fifth=record(5);fifth.state='open';p.update(fifth);await until(()=>!p.running);
    assert.equal(p.failed,false);assert.equal(p.transcripts,5);assert.equal(p.recoveries,4);assert.equal(p.networkRecoveries,3);p.cancel();
  });
  await test('manual retry clears outage counters and leaves no scheduled reconnect',async clock=>{
    global.fetch=async()=>{throw new TypeError('offline');};
    const p=new live.Pipeline(config,record(),()=>{});await p.pump();await clock.tick(3000);
    assert.equal(p.networkRecoveryAttempts,2);
    const server=api();global.fetch=server.fetch;await p.retry();
    assert.equal(p.failed,false);assert.equal(p.recoveries,0);assert.equal(p.networkRecoveries,0);
    const calls=server.calls.length;await clock.tick(60000);assert.equal(server.calls.length,calls);p.cancel();
  });
  if(process.argv[2]){
    if(fs.existsSync(process.argv[2]))throw Error('new report required');
    fs.writeFileSync(process.argv[2],JSON.stringify({scope:'controlled_virtual_clock_repeated_outages',checks_passed:passed,
      native_model_executed:false,actual_browser_measured:false,wall_clock_hour_verified:false,
      accuracy_improvement_verified:false,studies},null,2)+'\n');
  }
  console.log(`passed ${passed} controlled network checks`);
})().catch(error=>{Object.assign(global,original);console.error(error);process.exit(1);});

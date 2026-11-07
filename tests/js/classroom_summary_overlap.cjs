'use strict';
const assert = require('node:assert/strict');
const live = require('../../src/lecture_copilot/web/classroom-live-client.js');
const summaries = require('../../src/lecture_copilot/web/classroom-summary-client.js');
const {createHash, webcrypto} = require('node:crypto');
global.crypto ??= webcrypto;
const sha = 'a'.repeat(64), id = '3eebc413-c5e8-4f84-8c47-2d46ac8a71e3';
function record(count, state='open') {
  return {capture_id:id, sample_rate:16000, state, chunk_count:count, total_samples:count*480000,
    live_plan:{policy:'committed-live-v1',language:'en',decoding_hints_sha256:null}, decoding_hints:null,
    chunks:Array.from({length:count},(_,sequence)=>({sequence,start_sample:sequence*480000,sample_count:480000,size_bytes:960044,sha256:sha}))};
}
function receipt(sequence) {
 return {capture_id:id,sequence,requested_language:'en',result_sha256:sha,start_sample:sequence*480000,sample_count:480000,
 result:{source:{sha256:sha,size_bytes:960044,filename:`classroom-${id}-${String(sequence).padStart(3,'0')}.wav`},engine:'fixture',model_name:'fixture',language:'en',course:null,corrected_text:null,sample_rate:16000,channels:1,duration_seconds:30,inference_seconds:0,raw_text:'original',segments:[{start_seconds:0,end_seconds:1,text:'original'}]}};
}
function translated(sequence) {
  return {capture_id:id, sequence, requested_language:'en', start_sample:sequence*480000, sample_count:480000,
    source_transcript_sha256:sha, translation_sha256:(sequence ? 'd' : 'c').repeat(64), result:{source_text:'original',
      source_sha256:createHash('sha256').update('original').digest('hex'),source_language:'en',target_language:'zh-Hans',
      translated_text:'中文',chunks:[{source_text:'original',translated_text:'中文'}],engine:'ctranslate2-marian',model_name:'opus-mt-en-zh',
      model_sha256:sha,tokenizer_sha256:sha,engine_version:'fixture',inference_seconds:0,
      numeric_review:{policy:'arabic-decimal-presence-v1',requires_review:false,source_numbers:[],target_numbers:[],unmatched_source_numbers:[],unexpected_target_numbers:[]}}};
}
function bilingual(count=2) {const r=record(count);r.live_plan.translate_chinese=true;return r;}
function server(count=2, samples=480000) {
  const resize = value => {
    value.start_sample=value.sequence*samples;value.sample_count=samples;
    if(value.result.source){value.result.source.size_bytes=44+2*samples;value.result.duration_seconds=samples/16000;}
    return value;
  };
  const recognized=new Set(), saved=new Map(), calls=[], skipped=new Map();
  let handler=null;
  const fetch=async(url,options={})=>{
    if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:count,
      completed:[...recognized].sort((a,b)=>a-b).map(sequence=>({sequence,source_sha256:sha,result_sha256:sha}))});
    if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:count,window_chunks:4,entries:[]});
    if(url.includes('/translations?'))return Response.json({capture_id:id,language:'en',chunk_count:count,
      entries:Array.from({length:count},(_,sequence)=>({sequence,state:saved.has(sequence)?'completed':recognized.has(sequence)?skipped.get(sequence)??'pending':'missing_transcript',
        source_transcript_sha256:recognized.has(sequence)?sha:null,translation_sha256:saved.get(sequence)?.translation_sha256??null}))});
    const sequence=Number(url.match(/chunks\/(\d+)/)[1]);
    if(options.method==='POST')calls.push(`${url.includes('/translation')?'translate':'asr'}:${sequence}`);
    if(handler){const response=await handler(url,options,sequence);if(response)return response;}
    if(url.includes('/transcript')){if(options.method==='POST')recognized.add(sequence);return Response.json(resize(receipt(sequence)));}
    if(options.method==='POST'){assert.equal(JSON.parse(options.body).source_transcript_sha256,sha);saved.set(sequence,resize(translated(sequence)));}
    return Response.json(saved.get(sequence));
  };
  return {recognized,saved,calls,skipped,fetch,setHandler(fn){handler=fn;}};
}
const config = {captures_url:'/api/v1/captures',asr_timeout_seconds:90,summary_timeout_seconds:90,translation_timeout_seconds:60};

function summaryValue(end) {
  const first=Math.floor(end/4)*4, receipts=Array.from({length:end-first+1},(_,i)=>receipt(first+i));
  return {capture_id:id,requested_language:'en',end_sequence:end,summary_sha256:sha,
    source:{policy:'cited-window-v1',capture_id:id,requested_language:'en',end_sequence:end,
      sources:receipts.map(r=>({sequence:r.sequence,audio_sha256:sha,transcript_sha256:sha,
        start_sample:r.start_sample,sample_count:r.sample_count,detected_language:'en',timestamp_recovery:false})),
      segments:receipts.map(r=>({id:`${r.sequence}:0`,sequence:r.sequence,segment_index:0,start_seconds:0,end_seconds:1,text:'original'}))},
    output:{input_sha256:sha,request_sha256:sha,engine:'fixture',model_name:'fixture',inference_seconds:0,
      draft:{points:[{text:'摘要',citations:[`${first}:0`]}]}}};
}
function summaryServer() {
  const api=server(8), summariesSaved=new Map(), summaryCalls=[];
  let handler=null;
  const fetch=async(url,options={})=>{
    if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:8,window_chunks:4,
      entries:[3,7].map(end_sequence=>({end_sequence,state:summariesSaved.has(end_sequence)?'completed':'pending',
        input_sha256:sha,summary_sha256:summariesSaved.has(end_sequence)?sha:null}))});
    const match=url.match(/\/summaries\/(\d+)/);
    if(match){
      const end=Number(match[1]);
      if(options.method==='POST'){
        summaryCalls.push(end);
        if(handler){const response=await handler(end,options);if(response)return response;}
        summariesSaved.set(end,summaryValue(end));
      }
      return Response.json(summariesSaved.get(end));
    }
    return api.fetch(url,options);
  };
  return {...api,fetch,summariesSaved,summaryCalls,summaryHandler(fn){handler=fn;}};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function until(condition) {
  const end=performance.now()+2000;
  while(!condition()){if(performance.now()>end)throw Error('New captions blocked by pending summary');await tick();}
}
let passed=0;
(async()=>{
  for(const overlapTranslation of [false,true]){
    const api=summaryServer();global.fetch=api.fetch;
    let release;api.summaryHandler(async end=>{if(end===3)await new Promise(r=>{release=r;});});
    const p=new live.Pipeline(config,bilingual(4),()=>{},undefined,{overlapTranslation});
    const run=p.pump();await until(()=>release);
    try {
      p.update(bilingual(8));
      await until(()=>p.translations===8);
      assert.equal(p.transcripts,8);assert.equal(p.latestTranslation.value.sequence,7);
      assert.deepEqual(api.summaryCalls,[3]);assert.equal(p.summaryCount,0);
      const closed=bilingual(8);closed.state='completed';p.update(closed);
      assert.equal(p.closed,false);assert.equal(p.running,true);
    } finally {release();await run;}
    assert.equal(p.failed,false,p.error);assert.equal(p.closed,true);
    assert.equal(p.summaryCount,2);assert.deepEqual(api.summaryCalls,[3,7]);
    await p.retry();assert.deepEqual(api.summaryCalls,[3,7]);passed++;
  }
  // A late successful result after cancellation is not displayed. Retry reads
  // the server receipt instead of generating the same window again.
  {
    const api=summaryServer();global.fetch=api.fetch;let release;
    api.summaryHandler(async end=>{api.summariesSaved.set(end,summaryValue(end));
      await new Promise(r=>{release=r;});return Response.json(summaryValue(end));});
    const p=new live.Pipeline(config,bilingual(4),()=>{}),run=p.pump();await until(()=>release);
    p.cancel();assert.equal(p.running,true);assert.equal(p.retry(),undefined);
    release();await run;assert.equal(p.running,false);assert.equal(p.latest,null);
    api.summaryHandler(null);await p.retry();assert.equal(p.failed,false,p.error);
    assert.equal(p.latest.end_sequence,3);assert.deepEqual(api.summaryCalls,[3]);passed++;
  }
  // A recoverable summary failure pauses only that stage after captions advance.
  {
    const api=summaryServer();global.fetch=api.fetch;let release;
    api.summaryHandler(async()=>{await new Promise(r=>{release=r;});return Response.json({}, {status:503});});
    const p=new live.Pipeline(config,bilingual(4),()=>{}),run=p.pump();await until(()=>release);
    try {p.update(bilingual(8));await until(()=>p.translations===8);} finally {release();await run;}
    assert.equal(p.failed,false,p.error);assert.ok(p.stageErrors.summary);
    assert.deepEqual(api.summaryCalls,[3]);assert.equal(p.latest,null);passed++;
  }
  // Invalid summary receipts still fail closed and never appear as saved output.
  {
    const api=summaryServer();global.fetch=api.fetch;
    api.summaryHandler(async()=>{const damaged=summaryValue(3);damaged.output.input_sha256='f'.repeat(64);return Response.json(damaged);});
    const p=new live.Pipeline(config,bilingual(4),()=>{});await p.pump();
    assert.equal(p.failed,true);assert.match(p.error,/自动摘要来源不一致/);
    assert.equal(p.latest,null);assert.equal(p.running,false);passed++;
  }
  // A late summary validation failure aborts an in-flight caption request,
  // and pump ownership is retained until both tasks have settled.
  {
    const api=summaryServer();global.fetch=api.fetch;let release,asrStarted=false,aborted=false;
    api.summaryHandler(async()=>{await new Promise(r=>{release=r;});const bad=summaryValue(3);
      bad.source.sources[0].audio_sha256='f'.repeat(64);return Response.json(bad);});
    api.setHandler(async(url,options,sequence)=>{
      if(options.method==='POST'&&url.includes('/transcript')&&sequence===4){
        asrStarted=true;
        return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>{
          aborted=true;reject(options.signal.reason);
        },{once:true}));
      }
    });
    const p=new live.Pipeline(config,bilingual(4),()=>{}),run=p.pump();await until(()=>release);
    try {p.update(bilingual(5));await until(()=>asrStarted);} finally {release();await run;}
    assert.equal(aborted,true);assert.equal(p.failed,true);assert.equal(p.running,false);
    assert.equal(p.latest,null);assert.equal(p.transcripts,4);passed++;
  }
  console.log(`${passed} summary overlap checks passed`);
})().catch(error=>{console.error(error);process.exitCode=1;});

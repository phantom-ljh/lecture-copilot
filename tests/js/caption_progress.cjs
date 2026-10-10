'use strict';
const assert = require('node:assert/strict');
const {createHash, webcrypto} = require('node:crypto');
global.crypto ??= webcrypto;
const live = require('../../src/lecture_copilot/web/classroom-live-client.js');
const id = '3eebc413-c5e8-4f84-8c47-2d46ac8a71e3', audioSHA = 'a'.repeat(64), rawSHA = 'b'.repeat(64);
const config = {captures_url:'/api/v1/captures', asr_timeout_seconds:90, translation_timeout_seconds:60, summary_timeout_seconds:90};
function record(count=4) {
  return {capture_id:id, sample_rate:16000, state:'completed', chunk_count:count, total_samples:count*160000,
    live_plan:{policy:'committed-live-v1',language:'en',translate_chinese:true,summarize_chinese:false,decoding_hints_sha256:null},decoding_hints:null,
    chunks:Array.from({length:count},(_,sequence)=>({sequence,start_sample:sequence*160000,sample_count:160000,size_bytes:320044,sha256:audioSHA}))};
}
function original(sequence) {
  return {capture_id:id,sequence,requested_language:'en',result_sha256:rawSHA,start_sample:sequence*160000,sample_count:160000,
    result:{source:{sha256:audioSHA,size_bytes:320044,filename:`classroom-${id}-${String(sequence).padStart(3,'0')}.wav`},
      engine:'fixture',model_name:'fixture',language:'en',course:null,corrected_text:null,sample_rate:16000,channels:1,
      duration_seconds:10,inference_seconds:0,raw_text:'original',segments:[{start_seconds:0,end_seconds:1,text:'original'}]}};
}
function translated(sequence) {
  return {capture_id:id,sequence,requested_language:'en',start_sample:sequence*160000,sample_count:160000,
    source_transcript_sha256:rawSHA,translation_sha256:'c'.repeat(64),result:{source_text:'original',
      source_sha256:createHash('sha256').update('original').digest('hex'),source_language:'en',target_language:'zh-Hans',
      translated_text:'中文',chunks:[{source_text:'original',translated_text:'中文'}],engine:'ctranslate2-marian',model_name:'opus-mt-en-zh',
      model_sha256:audioSHA,tokenizer_sha256:audioSHA,engine_version:'fixture',inference_seconds:0,
      numeric_review:{policy:'arabic-decimal-presence-v1',requires_review:false,source_numbers:[],target_numbers:[],unmatched_source_numbers:[],unexpected_target_numbers:[]}}};
}
function server(count=4, mutate=null) {
  const raw = new Set(), saved = new Map(), calls = [], modelCalls = [];
  const rawIndex = () => ({capture_id:id,language:'en',chunk_count:count,
    completed:[...raw].sort((a,b)=>a-b).map(sequence=>({sequence,source_sha256:audioSHA,result_sha256:rawSHA}))});
  const translationIndex = () => ({capture_id:id,language:'en',chunk_count:count,
    entries:Array.from({length:count},(_,sequence)=>({sequence,state:saved.has(sequence)?'completed':raw.has(sequence)?'pending':'missing_transcript',
      source_transcript_sha256:raw.has(sequence)?rawSHA:null,translation_sha256:saved.has(sequence)?'c'.repeat(64):null}))});
  const combined = include => ({schema_version:'1',capture_id:id,language:'en',transcripts:rawIndex(),translations:include?translationIndex():null});
  const fetch = async (url, options={}) => {
    calls.push(url);
    if(url.includes('/progress?')){const value=combined(url.includes('include_translation=true'));if(mutate)mutate(value);return Response.json(value);}
    if(url.includes('/transcripts?'))return Response.json(rawIndex());
    if(url.includes('/translations?'))return Response.json(translationIndex());
    const sequence=Number(url.match(/chunks\/(\d+)/)[1]);
    if(options.method==='POST')modelCalls.push(`${url.includes('/translation')?'translation':'asr'}:${sequence}`);
    if(url.includes('/transcript')){if(options.method==='POST')raw.add(sequence);return Response.json(original(sequence));}
    if(options.method==='POST'){assert.equal(JSON.parse(options.body).source_transcript_sha256,rawSHA);saved.set(sequence,translated(sequence));}
    return Response.json(saved.get(sequence));
  };
  return {fetch,calls,modelCalls,combined,raw,saved};
}
async function run(combined, count=4) {
  const api=server(count);global.fetch=api.fetch;
  const p=new live.Pipeline({...config,caption_progress_available:combined},record(count),()=>{});
  await p.pump();assert.equal(p.failed,false,p.error);assert.equal(p.closed,true);
  assert.equal(p.transcripts,count);assert.equal(p.translations,count);
  return {api,p};
}
(async()=>{
  const separate=await run(false),combined=await run(true);
  assert.deepEqual(combined.api.modelCalls,separate.api.modelCalls);
  assert.deepEqual(combined.p.latestTranscript,separate.p.latestTranscript);
  assert.deepEqual(combined.p.latestTranslation,separate.p.latestTranslation);
  const separateMetadata=separate.api.calls.filter(u=>u.includes('/transcripts?')||u.includes('/translations?')).length;
  const combinedMetadata=combined.api.calls.filter(u=>u.includes('/progress?')).length;
  assert.equal(separateMetadata,18);assert.equal(combinedMetadata,9);
  assert.equal(combined.api.calls.some(u=>u.includes('/transcripts?')||u.includes('/translations?')),false);
  const initialCombinedRequests=combined.api.calls.length;
  const before=combined.api.modelCalls.length;await combined.p.retry();assert.equal(combined.api.modelCalls.length,before);
  for(const mutate of [
    v=>{v.schema_version='2';},v=>{v.capture_id='wrong';},v=>{v.language='zh';},
    v=>{v.transcripts.completed=[{sequence:0,source_sha256:'f'.repeat(64),result_sha256:rawSHA}];},
    v=>{v.translations.chunk_count++;},v=>{v.translations.entries[0].source_transcript_sha256=rawSHA;},
    v=>{v.translations.entries[0].state='pending';},v=>{v.translations=null;}
  ]) {
    const api=server(4,mutate);global.fetch=api.fetch;
    const p=new live.Pipeline({...config,caption_progress_available:true},record(),()=>{});
    await p.pump();assert.equal(p.failed,true);assert.equal(api.modelCalls.length,0);
    assert.equal(p.latestTranscript,null);assert.equal(p.latestTranslation,null);
  }
  // Disabled translations must neither request nor accept translation metadata.
  const api=server(2);global.fetch=api.fetch;const r=record(2);r.live_plan.translate_chinese=false;
  const p=new live.Pipeline({...config,caption_progress_available:true},r,()=>{});await p.pump();
  assert.equal(p.failed,false,p.error);assert.equal(p.transcripts,2);
  assert.equal(api.calls.filter(u=>u.includes('/progress?')).every(u=>u.includes('include_translation=false')),true);
  const invalid=api.combined(true);assert.throws(()=>live.captionProgress(r,'en',invalid,false));
  // A newer append can be filtered to our acknowledged prefix, but stages must agree.
  const ahead=server(3);const snapshot=ahead.combined(true);
  assert.equal(live.captionProgress(record(2),'en',snapshot,true).translations.entries.length,2);
  // Translation can wait while ASR keeps updating, without duplicate model calls.
  const overlap=server(4);let release;
  global.fetch=async(url,options={})=>{
    if(url.includes('/translation') && options.method==='POST' && url.includes('/chunks/0/'))
      await new Promise(resolve=>{release=resolve;});
    return overlap.fetch(url,options);
  };
  const parallel=new live.Pipeline({...config,caption_progress_available:true},record(),value=>{
    if(value.latestTranscript?.sequence===3)release?.();
  },undefined,{overlapTranslation:true});
  await parallel.pump();assert.equal(parallel.failed,false,parallel.error);
  assert.equal(parallel.transcripts,4);assert.equal(parallel.translations,4);
  assert.equal(new Set(overlap.modelCalls).size,8);
  assert.equal(overlap.calls.some(u=>u.includes('/progress?')&&u.includes('include_translation=false')),true);
  // A network error cannot silently downgrade to extra legacy polling.
  let requests=0;global.fetch=async()=>{requests++;return Response.json({}, {status:503});};
  const unavailable=new live.Pipeline({...config,caption_progress_available:true},record(),()=>{});
  await unavailable.pump();assert.equal(unavailable.failed,true);assert.equal(requests,1);
  // Cancelling while waiting for metadata prevents any model work or subtitle update.
  let started;const waiting=new Promise(resolve=>{started=resolve;});
  global.fetch=async(url,options)=>{started();return new Promise((resolve,reject)=>{
    options.signal.addEventListener('abort',()=>reject(new DOMException('cancelled','AbortError')),{once:true});
  });};
  const cancelled=new live.Pipeline({...config,caption_progress_available:true},record(),()=>{});
  const pending=cancelled.pump();await waiting;cancelled.cancel();await pending;
  assert.equal(cancelled.running,false);assert.equal(cancelled.latestTranscript,null);
  const full=await run(true,720);assert.equal(full.p.report().captured_audio_seconds,7200);
  assert.equal(full.p.timings.recent.length,32);assert.equal(full.api.modelCalls.length,1440);
  const report={schema_version:'1',scope:'synthetic_request_count_comparison',native_models:false,real_network:false,
    acoustic_accuracy_measured:false,wall_clock_endurance_verified:false,fixture_chunks:4,fixture_audio_seconds:40,
    separate:{metadata_requests:separateMetadata,total_requests:separate.api.calls.length,model_requests:separate.api.modelCalls.length},
    combined:{metadata_requests:combinedMetadata,total_requests:initialCombinedRequests,model_requests:8},
    metadata_request_reduction_fraction:1-combinedMetadata/separateMetadata,outputs_identical:true,
    two_hour_synthetic:{chunks:720,model_requests:1440,completed:true}};
  assert.equal(report.combined.total_requests,17);
  if(process.argv.includes('--report'))console.log(JSON.stringify(report,null,2));
  else console.log('combined progress contracts passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

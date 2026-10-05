'use strict';
const assert = require('node:assert/strict');
const live = require('../../src/lecture_copilot/web/classroom-live-client.js');
const summaries = require('../../src/lecture_copilot/web/classroom-summary-client.js');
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
const config = {captures_url:'/api/v1/captures',asr_timeout_seconds:90,summary_timeout_seconds:90};
let passed=0;
async function test(fn) {await fn();passed++;}
(async()=>{
 await test(()=>{
   assert.deepEqual(summaries.ends(5,true),[3]);assert.deepEqual(summaries.ends(5,false),[3,4]);
   assert.equal(live.checkRecord(record(1),record(2)).chunk_count,2);
   const changed=record(2);changed.live_plan.language='zh';assert.throws(()=>live.checkRecord(record(1),changed));
   const damaged=record(2);damaged.chunks[0].sha256='b'.repeat(64);assert.throws(()=>live.checkRecord(record(1),damaged));
   assert.throws(()=>live.checkRecord(record(2,'completed'),record(3,'completed')));
 });
 await test(()=>{
   const r=record(1), completed=[0,1].map(sequence=>({sequence,source_sha256:sha,result_sha256:sha}));
   const p={capture_id:id,language:'en',chunk_count:2,completed};
   assert.equal(live.rawProgress(r,'en',p).completed.length,1);
   assert.throws(()=>live.rawProgress(r,'en',{...p,completed:completed.reverse()}));
   assert.equal(live.summaryProgress(record(3),'en',{capture_id:id,language:'en',chunk_count:4,window_chunks:4,entries:[{end_sequence:3,state:'missing_transcripts',input_sha256:null,summary_sha256:null}]}).entries.length,0);
 });
 await test(async()=>{
   const completed=[],posts=[];let release,began;
   const ready=new Promise(resolve=>{began=resolve;});
   global.fetch=async(url,options)=>{
     if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:3,completed:completed.map(sequence=>({sequence,source_sha256:sha,result_sha256:sha}))});
     if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:3,window_chunks:4,entries:[]});
     const sequence=Number(url.match(/chunks\/(\d+)/)[1]);posts.push(sequence);assert.equal(options.method,'POST');
     if(sequence===0){began();await new Promise(resolve=>{release=resolve;});}
     completed.push(sequence);return Response.json(receipt(sequence));
   };
   const pipeline=new live.Pipeline(config,record(1),()=>{}), run=pipeline.pump();await ready;
   pipeline.update(record(2));pipeline.update(record(3));release();await run;
   assert.deepEqual(posts,[0,1,2]);assert.equal(pipeline.transcripts,3);assert.equal(pipeline.running,false);
 });
 await test(async()=>{
   let posts=0;
   global.fetch=async url=>{
     if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:2,completed:[]});
     if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:2,window_chunks:4,entries:[]});
     posts++;return Response.json({}, {status:502});
   };
   const pipeline=new live.Pipeline(config,record(1),()=>{});await pipeline.pump();assert.equal(pipeline.failed,true);
   pipeline.update(record(2));assert.equal(posts,1);await pipeline.retry();assert.equal(posts,2);
 });
 await test(async()=>{
   let release,began,posts=0;const ready=new Promise(resolve=>{began=resolve;});
   global.fetch=async url=>{
     if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:2,completed:[]});
     if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:2,window_chunks:4,entries:[]});
     posts++;began();await new Promise(resolve=>{release=resolve;});return Response.json(receipt(0));
   };
   const pipeline=new live.Pipeline(config,record(2),()=>{}),run=pipeline.pump();await ready;
   pipeline.cancel();release();await run;assert.equal(posts,1);assert.equal(pipeline.transcripts,0);assert.equal(pipeline.running,false);
 });
 console.log(`${passed} live checks passed`);
})().catch(error=>{console.error(error);process.exitCode=1;});

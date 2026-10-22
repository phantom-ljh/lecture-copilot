'use strict';
const assert = require('node:assert/strict'), {createHash} = require('node:crypto');
const client = require('../../src/lecture_copilot/web/classroom-translation-client.js');
const rawClient = require('../../src/lecture_copilot/web/classroom-transcript-client.js');
const id='3eebc413-c5e8-4f84-8c47-2d46ac8a71e3', sha='a'.repeat(64), digest='b'.repeat(64), target='c'.repeat(64);
const record={capture_id:id,state:'completed',chunk_count:2,chunks:[0,1].map(sequence=>({sequence,start_sample:sequence*480000,sample_count:480000,size_bytes:960044,sha256:sha}))};
const config={captures_url:'/api/v1/captures',translation_timeout_seconds:10};
function raw(sequence){return {capture_id:id,sequence,requested_language:'en',start_sample:sequence*480000,sample_count:480000,result_sha256:digest,
 result:{source:{sha256:sha,size_bytes:960044,filename:`classroom-${id}-${String(sequence).padStart(3,'0')}.wav`},course:null,corrected_text:null,
  sample_rate:16000,channels:1,duration_seconds:30,inference_seconds:0,engine:'fixture',model_name:'fixture',language:'en',
  segments:[{start_seconds:0,end_seconds:1,text:' original '}],raw_text:' original '}};}
function entry(sequence,state='pending'){return {sequence,state,source_transcript_sha256:digest,translation_sha256:state==='completed'?target:null};}
function progress(entries=[entry(0),entry(1)]){return {capture_id:id,language:'en',chunk_count:2,entries};}
function translated(sequence){return {capture_id:id,sequence,requested_language:'en',start_sample:sequence*480000,sample_count:480000,
 source_transcript_sha256:digest,translation_sha256:target,result:{source_text:' original ',source_sha256:createHash('sha256').update(' original ').digest('hex'),
  source_language:'en',target_language:'zh-Hans',translated_text:' 译文 ',chunks:[{source_text:' original ',translated_text:' 译文 '}],
  engine:'ctranslate2-marian',model_name:'opus-mt-en-zh',model_sha256:sha,tokenizer_sha256:sha,engine_version:'synthetic-fixture',inference_seconds:0,
  numeric_review:{policy:'arabic-decimal-presence-v1',requires_review:false,source_numbers:[],target_numbers:[],unmatched_source_numbers:[],unexpected_target_numbers:[]}}};}
(async()=>{
 assert.equal(client.eligibility({language:'en',raw_text:'\x85\x1c'}),'empty');
 assert.equal(client.eligibility({language:'en',raw_text:'\ufeff'}),'pending');
 assert.equal(client.eligibility({language:'en',raw_text:'a\0'}),'unsupported_text');
 assert.equal(client.eligibility({language:'en',raw_text:'🙂'.repeat(6000)}),'pending');
 assert.equal(client.eligibility({language:'en',raw_text:'🙂'.repeat(6001)}),'unsupported_text');
 assert.equal(client.eligibility({language:'zh',raw_text:'中文'}),'unsupported_language');
 assert.throws(()=>client.index(record,'en',progress([entry(1),entry(0)])));
 await client.validate(record,'en',entry(0),translated(0),raw(0),rawClient,new AbortController().signal);
 const v2=translated(0);v2.result.numeric_review.policy='scaled-number-presence-v2';
 await client.validate(record,'en',entry(0),v2,raw(0),rawClient,new AbortController().signal);
 v2.result.numeric_review.policy='unknown';
 await assert.rejects(client.validate(record,'en',entry(0),v2,raw(0),rawClient,new AbortController().signal));
 const recovered=translated(0);recovered.result.chunks[0].decode_recovery='punctuation_split_after_decode_limit';
 await client.validate(record,'en',entry(0),recovered,raw(0),rawClient,new AbortController().signal);
 assert.match(client.recoveryWarning(recovered.result),/分句恢复/);
 assert.equal(client.recoveryWarning(translated(0).result),'');
 const invalidRecovery=translated(0);invalidRecovery.result.chunks[0].decode_recovery='invented';
 await assert.rejects(client.validate(record,'en',entry(0),invalidRecovery,raw(0),rawClient,new AbortController().signal));
 const wrong=translated(0);wrong.source_transcript_sha256=sha;
 await assert.rejects(client.validate(record,'en',entry(0),wrong,raw(0),rawClient,new AbortController().signal));
 const calls=[];
 global.fetch=async(url,options)=>{
  if(url.includes('/translations?'))return Response.json(progress([entry(0,'completed'),entry(1)]));
  if(url.includes('/transcript?'))return Response.json(raw(1));
  calls.push(url);assert.equal(JSON.parse(options.body).source_transcript_sha256,digest);return Response.json(translated(1));
 };
 let queue=new client.Queue(config,record,'en',()=>{});await queue.run();assert.equal(calls.length,1);assert.equal(queue.entries[1].state,'completed');
 let release,began;const ready=new Promise(r=>{began=r;});
 global.fetch=async url=>{
  if(url.includes('/translations?'))return Response.json(progress());
  if(url.includes('/transcript?'))return Response.json(raw(0));
  began();await new Promise(r=>{release=r;});return Response.json(translated(0));
 };
 queue=new client.Queue(config,record,'en',()=>{});const run=queue.run();await ready;queue.cancel();release();await run;
 assert.equal(queue.entries[0].state,'pending');
 const payload={schema_version:'1',kind:'classroom_bilingual_transcripts',sample_rate:16000,time_basis:'sample_offset_seconds',capture:record,requested_language:'en',
  entries:[{sequence:0,state:'completed',transcript:raw(0),translation:translated(0)},{sequence:1,state:'pending',transcript:raw(1),translation:null}],
  counts:{missing_transcript:0,empty:0,unsupported_language:0,unsupported_text:0,pending:1,completed:1}};
 await client.validateExport(record,'en',payload,rawClient,new AbortController().signal);
 payload.entries[1].state='empty';
 await assert.rejects(client.validateExport(record,'en',payload,rawClient,new AbortController().signal));
 console.log('classroom translation contract checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

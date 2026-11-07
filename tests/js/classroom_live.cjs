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
let passed=0;
async function test(fn, budgetMilliseconds=5000) {
  let timer;
  try {
    await Promise.race([fn(),new Promise((_,reject)=>{
      timer=setTimeout(()=>reject(new Error(`live test ${passed+1} timed out`)),budgetMilliseconds);
    })]);passed++;
  } finally {clearTimeout(timer);}
}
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
   pipeline.update(record(2));while(pipeline.running)await new Promise(resolve=>setTimeout(resolve,1));
   assert.equal(posts,2);assert.equal(pipeline.recoveries,1);
   await pipeline.retry();assert.equal(posts,3);
 });
 await test(async()=>{
   let release,began,posts=0;const ready=new Promise(resolve=>{began=resolve;});
   global.fetch=async url=>{
     if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:2,completed:[]});
     if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:2,window_chunks:4,entries:[]});
     posts++;began();await new Promise(resolve=>{release=resolve;});return Response.json(receipt(0));
   };
   const pipeline=new live.Pipeline(config,record(2),()=>{}),run=pipeline.pump();await ready;
   pipeline.cancel();release();await run;assert.equal(posts,1);assert.equal(pipeline.transcripts,0);assert.equal(pipeline.latestTranscript,null);assert.equal(pipeline.running,false);
 });
 await test(()=>{
   const entries=[0,1].map(sequence=>({sequence,state:'pending',source_transcript_sha256:sha,translation_sha256:null}));
   const progress={capture_id:id,language:'en',chunk_count:2,entries};
   assert.equal(live.translationProgress(bilingual(1),'en',progress).entries.length,1);
   assert.throws(()=>live.translationProgress(bilingual(1),'en',{...progress,entries:[entries[1],entries[0]]}));
   const changed=bilingual(2);changed.live_plan.translate_chinese=false;assert.throws(()=>live.checkRecord(bilingual(1),changed));
   const invalid=bilingual();invalid.live_plan.language='zh';assert.throws(()=>live.checkRecord(invalid,invalid));
 });
 await test(async()=>{
   const api=server();global.fetch=api.fetch;
   const pipeline=new live.Pipeline(config,bilingual(),()=>{});await pipeline.pump();
   assert.deepEqual(api.calls,['asr:0','translate:0','asr:1','translate:1']);assert.equal(pipeline.translations,2);
   assert.equal(pipeline.latestTranslation.value.sequence,1);assert.equal(pipeline.latestTranslation.original.result.raw_text,'original');
   const restored=new live.Pipeline(config,bilingual(),()=>{});await restored.pump();
   assert.equal(api.calls.length,4);assert.equal(restored.latestTranslation.value.sequence,1);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   api.setHandler((url,options)=>{
     if(url.includes('/transcript?')){const native=receipt(0);native.result_sha256='f'.repeat(64);return Response.json(native);}
   });
   const pipeline=new live.Pipeline(config,bilingual(1),()=>{});await pipeline.pump();
   assert.equal(pipeline.failed,true);assert.deepEqual(api.calls,[]);assert.match(pipeline.error,/已保存自动原文回执不一致/);
 });
 await test(async()=>{
   const api=server();global.fetch=api.fetch;api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status:502}):null);
   const pipeline=new live.Pipeline(config,bilingual(),()=>{});await pipeline.pump();
   assert.equal(pipeline.failed,false);assert.match(pipeline.stageErrors.translation,/翻译请求失败/);
   assert.deepEqual(api.calls,['asr:0','translate:0','asr:1']);api.setHandler(null);await pipeline.retry();
   assert.deepEqual(api.calls,['asr:0','translate:0','asr:1','translate:0','translate:1']);
   const cancelledApi=server();global.fetch=cancelledApi.fetch;
   let release,began;const ready=new Promise(resolve=>{began=resolve;});
   cancelledApi.setHandler(async(url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST'){
       cancelledApi.saved.set(sequence,translated(sequence));began();await new Promise(resolve=>{release=resolve;});return Response.json(translated(sequence));
     }
   });
   const cancelled=new live.Pipeline(config,bilingual(),()=>{}),run=cancelled.pump();await ready;cancelled.cancel();release();await run;
   assert.equal(cancelled.latestTranslation,null);assert.deepEqual(cancelledApi.calls,['asr:0','translate:0']);
   cancelledApi.setHandler(null);await cancelled.retry();
   assert.deepEqual(cancelledApi.calls,['asr:0','translate:0','asr:1','translate:1']);
 });
 await test(async()=>{
   const api=server();global.fetch=api.fetch;[0,1].forEach(i=>api.recognized.add(i));
   api.skipped.set(0,'unsupported_language');api.skipped.set(1,'empty');
   const pipeline=new live.Pipeline(config,bilingual(),()=>{});await pipeline.pump();
   assert.equal(pipeline.translationSkipped,2);assert.equal(pipeline.failed,false);assert.deepEqual(api.calls,[]);
 });
 await test(async()=>{
   const api=server(), selected=record(2);selected.live_plan.summarize_chinese=false;
   global.fetch=async(...args)=>{
     assert.ok(!args[0].includes('/summaries')&&!args[0].includes('/translation'));
     return api.fetch(...args);
   };
   const pipeline=new live.Pipeline(config,selected,()=>{});await pipeline.pump();
   assert.equal(pipeline.failed,false);assert.deepEqual(api.calls,['asr:0','asr:1']);
   assert.equal(pipeline.latestTranscript.sequence,1);assert.equal(pipeline.latestTranscript.result.raw_text,'original');
   const restored=new live.Pipeline(config,selected,()=>{});await restored.pump();
   assert.equal(api.calls.length,2);assert.equal(restored.latestTranscript.sequence,1);
   assert.equal(restored.latestTranscript.result_sha256,sha);
   const summaryStatus={capture_id:id,language:'en',chunk_count:4,window_chunks:4,entries:[]};
   const four=record(4);four.live_plan.summarize_chinese=false;assert.equal(summaries.index(four,'en',summaryStatus).entries.length,0);
   assert.throws(()=>summaries.index(four,'en',{...summaryStatus,entries:[{end_sequence:3,state:'missing_transcript',input_sha256:null,summary_sha256:null}]}));
   const changed=structuredClone(selected);changed.live_plan.summarize_chinese=true;
   assert.throws(()=>live.checkRecord(selected,changed));
 });
 await test(async()=>{
   const api=server(), selected=bilingual();selected.live_plan.summarize_chinese=false;
   global.fetch=async(...args)=>{assert.ok(!args[0].includes('/summaries'));return api.fetch(...args);};
   const pipeline=new live.Pipeline(config,selected,()=>{});await pipeline.pump();
   assert.equal(pipeline.failed,false);assert.equal(pipeline.latestTranscript.sequence,1);
   assert.equal(pipeline.latestTranslation.value.sequence,1);
   assert.deepEqual(api.calls,['asr:0','translate:0','asr:1','translate:1']);
 });
 await test(async()=>{
   const api=server(1),selected=record(1);selected.live_plan.summarize_chinese=false;api.recognized.add(0);global.fetch=api.fetch;
   api.setHandler(url=>{if(url.includes('/transcript?')){const raw=receipt(0);raw.result_sha256='f'.repeat(64);return Response.json(raw);}});
   const pipeline=new live.Pipeline(config,selected,()=>{});await pipeline.pump();
   assert.equal(pipeline.failed,true);assert.equal(pipeline.latestTranscript,null);assert.deepEqual(api.calls,[]);
   api.setHandler(url=>{if(url.includes('/transcript?')){const raw=receipt(0);raw.result.raw_text='';raw.result.segments=[];return Response.json(raw);}});
   await pipeline.retry();assert.equal(pipeline.failed,false);assert.equal(pipeline.latestTranscript.result.raw_text,'');
   assert.deepEqual(api.calls,[]);
 });
 await test(async()=>{
   for (const status of [502,503,504]) {
     const api=server(5), selected=bilingual(5);global.fetch=async(url,options)=>{
       if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:5,window_chunks:4,
         entries:[{end_sequence:3,state:api.recognized.size>=4?'pending':'missing_transcript',input_sha256:sha,summary_sha256:null}]});
       if(url.endsWith('/summaries/3')){api.calls.push('summary:3');return Response.json({}, {status});}
       return api.fetch(url,options);
     };
     const pipeline=new live.Pipeline(config,selected,()=>{});await pipeline.pump();
     assert.equal(pipeline.failed,false);assert.ok(pipeline.stageErrors.summary);
     assert.equal(pipeline.transcripts,5);assert.equal(pipeline.translations,5);
     assert.equal(api.calls.filter(c=>c==='summary:3').length,1);
     assert.equal(pipeline.latestTranscript.sequence,4);assert.equal(pipeline.latestTranslation.value.sequence,4);
   }
 });
 await test(async()=>{
   for (const status of [409,413,500]) {
     const api=server();global.fetch=api.fetch;
     api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status}):null);
     const pipeline=new live.Pipeline(config,bilingual(),()=>{});await pipeline.pump();
     assert.equal(pipeline.failed,true);assert.deepEqual(pipeline.stageErrors,{});
     assert.equal(pipeline.transcripts,1);assert.equal(pipeline.latestTranslation,null);
   }
 });
 await test(async()=>{
   const api=server(3);global.fetch=api.fetch;
   api.setHandler((url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST') {
       api.saved.set(sequence,translated(sequence));return Response.json({}, {status:504});
     }
   });
   const pipeline=new live.Pipeline(config,bilingual(1),()=>{});await pipeline.pump();
   assert.ok(pipeline.stageErrors.translation);assert.equal(pipeline.latestTranslation,null);
   pipeline.update(bilingual(3));while(pipeline.running)await new Promise(resolve=>setTimeout(resolve,1));
   assert.equal(pipeline.transcripts,3);assert.equal(api.calls.filter(c=>c.startsWith('translate')).length,2);
   assert.equal(pipeline.recoveries,1);assert.equal(api.calls.filter(c=>c==='translate:0').length,1);
   api.setHandler(null);await pipeline.retry();assert.deepEqual(pipeline.stageErrors,{});
   assert.equal(pipeline.translations,3);assert.equal(api.calls.filter(c=>c==='translate:0').length,1);
 });
 await test(async()=>{
   const r=bilingual(3), q=live.queueStats(r,new Set([0,2]),new Set([2]));
   assert.deepEqual(q,{asr_chunks:1,asr_audio_seconds:30,translation_chunks:1,translation_audio_seconds:30});
 });
 await test(async()=>{
   const r=bilingual(2);r.chunks[1].sample_count=16000;
   assert.equal(live.queueStats(r,new Set([0]),new Set([0])).asr_audio_seconds,0);
   r.state='completed';
   assert.equal(live.queueStats(r,new Set([0]),new Set([0])).asr_audio_seconds,1);
 });
 await test(async()=>{
   assert.equal(live.queueStats(record(2),new Set([0,1]),new Set()).translation_chunks,0);
 });
 await test(async()=>{
   const api=server(2);global.fetch=api.fetch;
   const p=new live.Pipeline(config,bilingual(2),()=>{});
   await p.pump();assert.equal(p.failed,false);
   assert.deepEqual(live.queueStats(p.record,p.recognized,p.translationFinished),
     {asr_chunks:0,asr_audio_seconds:0,translation_chunks:0,translation_audio_seconds:0});
 });
 for(const seconds of [10,15,30]) await test(async()=>{
   // Simulated one-hour arrival sequence: no wall-clock sleeps or native model claim.
   const count=3600/seconds, samples=seconds*16000;
   const api=server(count,samples);global.fetch=api.fetch;
   const hour = n => {const r=bilingual(n);r.live_plan.summarize_chinese=false;
     r.total_samples=n*samples;r.chunks.forEach(c=>{c.start_sample=c.sequence*samples;c.sample_count=samples;c.size_bytes=44+2*samples;});return r;};
   const p=new live.Pipeline(config,hour(0),()=>{});
   for(let n=1;n<=count;n++){
     p.update(hour(n));while(p.running)await new Promise(resolve=>setTimeout(resolve,0));
     assert.equal(p.failed,false, `chunk ${n}: ${p.error}`);assert.equal(p.transcripts,n);assert.equal(p.translations,n);
     assert.equal(p.latestTranslation.value.sequence,n-1);
   }
   const closed=hour(count);closed.state='completed';p.update(closed);
   while(p.running)await new Promise(resolve=>setTimeout(resolve,0));
   assert.equal(p.closed,true);assert.equal(new Set(api.calls).size,count*2);assert.equal(api.calls.length,count*2);
   assert.equal(p.record.total_samples/16000,3600);
   const resumed=new live.Pipeline(config,closed,()=>{});await resumed.pump();
   assert.equal(resumed.translations,count);assert.equal(api.calls.length,count*2);
   const report=p.report();assert.equal(report.timings.counts.completed,count*2);
   assert.equal(report.timings.recent.length,32);assert.equal(report.timings.latest_pair.sequence,count-1);
   assert.ok(report.queue_observations_audio_seconds.length<=3);
   assert.equal(resumed.report().timings.counts.completed,0);
   assert.equal(resumed.report().timings.latest_pair,null);
   assert.equal(JSON.stringify(report).includes('original'),false);
   assert.equal(JSON.stringify(report).includes(id),false);
 },30000); // Hundreds of synthetic calls verify continuity, not a 5-second latency SLA.
 await test(async()=>{
   const api=server(4);global.fetch=api.fetch;
   api.setHandler((url,options)=>options.method==='POST'?Response.json({}, {status:502}):null);
   const p=new live.Pipeline(config,bilingual(1),()=>{});await p.pump();
   for(let n=2;n<=4;n++){p.update(bilingual(n));while(p.running)await new Promise(resolve=>setTimeout(resolve,0));}
   assert.equal(api.calls.length,3);assert.equal(p.failed,true);assert.equal(p.recoveries,2);
   p.update(bilingual(4));assert.equal(api.calls.length,3);
 });
 await test(async()=>{
   const api=server(2);global.fetch=api.fetch;
   api.setHandler((url,options)=>options.method==='POST'?Response.json({}, {status:422}):null);
   const p=new live.Pipeline(config,bilingual(1),()=>{});await p.pump();p.update(bilingual(2));
   assert.equal(api.calls.length,1);assert.equal(p.recoveries,0);assert.equal(p.failed,true);
 });
 await test(async()=>{
   const r=bilingual(1);r.chunks[0].sample_count=240000;r.chunks[0].size_bytes=480044;r.total_samples=240000;
   assert.equal(live.queueStats(r,new Set(),new Set()).asr_audio_seconds,15);
   const api=server(1);global.fetch=async(url,options)=>{
     const response=await api.fetch(url,options), body=await response.json();
     if(body.sample_count){body.sample_count=240000;body.result.source.size_bytes=480044;body.result.duration_seconds=15;}
     return Response.json(body);
   };
   r.live_plan.translate_chinese=false;r.live_plan.summarize_chinese=false;
   const p=new live.Pipeline(config,r,()=>{});await p.pump();
   assert.equal(p.failed,false,p.error);assert.equal(p.transcripts,1);
 });

 await test(async()=>{
   const api=server(3);global.fetch=api.fetch;
   let release,began,english;const started=new Promise(r=>{began=r;}),fresh=new Promise(r=>{english=r;});
   api.setHandler(async(url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST'&&sequence===0){
       began();await new Promise(r=>{release=r;});
     }
   });
   const r=bilingual(3);r.state='completed';r.live_plan.summarize_chinese=false;
   const p=new live.Pipeline(config,r,value=>{
     if(value.latestTranscript?.sequence===2)english();
   },undefined,{overlapTranslation:true});
   const run=p.pump();await started;await fresh;
   assert.equal(p.latestTranslation,null);assert.equal(p.transcripts,3);assert.equal(p.running,true);
   assert.equal(api.calls.filter(c=>c.startsWith('translate:')).length,1);
   assert.equal(p.report().scheduling_policy,'bounded-asr-translation-overlap');
   release();await run;
   assert.equal(p.failed,false,p.error);assert.equal(p.translations,3);assert.equal(p.closed,true);
   assert.equal(p.latestTranslation.value.sequence,2);
   assert.equal(api.calls.filter(c=>c.startsWith('translate:')).length,3);
   const restored=new live.Pipeline(config,p.record,()=>{},undefined,{overlapTranslation:true});
   await restored.pump();assert.equal(api.calls.length,6);assert.equal(restored.translations,3);
 });
 await test(async()=>{
   const api=server();global.fetch=api.fetch;
   let release,began;const ready=new Promise(r=>{began=r;});
   api.setHandler(async(url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST'){
       api.saved.set(sequence,translated(sequence));began();await new Promise(r=>{release=r;});
       return Response.json(translated(sequence));
     }
   });
   const p=new live.Pipeline(config,bilingual(),()=>{},undefined,{overlapTranslation:true});
   const run=p.pump();await ready;p.cancel();assert.equal(p.running,true);
   await p.retry();assert.equal(p.enabled,false); // No new ownership while old request waits.
   release();await run;assert.equal(p.running,false);assert.equal(p.latestTranslation,null);
   api.setHandler(null);await p.retry();
   assert.equal(p.failed,false,p.error);assert.equal(p.translations,2);
   assert.equal(api.calls.filter(c=>c==='translate:0').length,1);
 });
 await test(async()=>{
   const api=server(3);global.fetch=api.fetch;
   api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status:503}):null);
   const p=new live.Pipeline(config,bilingual(3),()=>{},undefined,{overlapTranslation:true});await p.pump();
   assert.equal(p.failed,false);assert.ok(p.stageErrors.translation);assert.equal(p.transcripts,3);
   assert.equal(api.calls.filter(c=>c.startsWith('translate:')).length,1);
   api.setHandler(null);await p.retry();assert.equal(p.translations,3);assert.equal(p.failed,false,p.error);
 });
 await test(async()=>{
   const api=server();global.fetch=api.fetch;
   api.setHandler((url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST'){
       const value=translated(sequence);value.source_transcript_sha256='f'.repeat(64);
       return Response.json(value);
     }
   });
   const p=new live.Pipeline(config,bilingual(),()=>{},undefined,{overlapTranslation:true});await p.pump();
   assert.equal(p.failed,true);assert.equal(p.latestTranslation,null);assert.equal(p.running,false);
   assert.match(p.error,/来源|原文/);assert.equal(api.calls.filter(c=>c.startsWith('translate:')).length,1);
 });
 for(const seconds of [10,15]) await test(async()=>{
   const samples=seconds*16000,count=3600/seconds,api=server(count,samples);global.fetch=api.fetch;
   const r=bilingual(count);r.live_plan.summarize_chinese=false;r.total_samples=count*samples;
   r.chunks.forEach(c=>{c.start_sample=c.sequence*samples;c.sample_count=samples;c.size_bytes=44+2*samples;});
   const p=new live.Pipeline(config,r,()=>{},undefined,{overlapTranslation:true});await p.pump();
   assert.equal(p.failed,false,p.error);assert.equal(p.transcripts,count);assert.equal(p.translations,count);
   assert.equal(api.calls.length,count*2);assert.equal(p.latestTranscript.sequence,count-1);
   assert.equal(p.latestTranslation.value.sequence,count-1);
   assert.equal(p.timings.recent.length,32);
 });

 await test(async()=>{
   const api=server(3);global.fetch=api.fetch;
   let release,began,english;const started=new Promise(r=>{began=r;}),fresh=new Promise(r=>{english=r;});
   api.setHandler(async(url,options,sequence)=>{
     if(url.includes('/translation')&&options.method==='POST'&&sequence===0){
       began();await new Promise(r=>{release=r;});
     }
   });
   const first=bilingual(1);first.live_plan.summarize_chinese=false;
   const p=new live.Pipeline(config,first,value=>{
     if(value.latestTranscript?.sequence===2)english();
   },undefined,{overlapTranslation:true});
   const run=p.pump();await started;
   const more=bilingual(3);more.live_plan.summarize_chinese=false;p.update(more);
   await fresh;assert.equal(p.transcripts,3);assert.equal(p.latestTranslation,null);
   assert.equal(p.report().caption_waits.observed_chunks,2);
   assert.equal(p.report().caption_waits.stages.asr.count,2);
   assert.equal(p.report().caption_waits.stages.translation.count,0);
   assert.equal(api.calls.filter(c=>c.startsWith('translate:')).length,1);
   release();await run;assert.equal(p.failed,false,p.error);assert.equal(p.translations,3);
   assert.equal(p.report().caption_waits.stages.translation.count,2);
 });

 await test(async()=>{
   const api=server(3);global.fetch=api.fetch;let aborted=false;
   api.setHandler((url,options,sequence)=>{
     if(options.method==='POST'&&url.includes('/transcript')&&sequence===1){
       return new Promise((_,reject)=>{
         const stop=()=>{aborted=true;reject(new DOMException('cancelled','AbortError'));};
         if(options.signal.aborted)stop();else options.signal.addEventListener('abort',stop,{once:true});
       });
     }
     if(options.method==='POST'&&url.includes('/translation')){
       const value=translated(sequence);value.source_transcript_sha256='f'.repeat(64);
       return Response.json(value);
     }
   });
   const r=bilingual(3);r.live_plan.summarize_chinese=false;
   const p=new live.Pipeline(config,r,()=>{},undefined,{overlapTranslation:true});await p.pump();
   assert.equal(aborted,true);assert.equal(p.failed,true);assert.equal(p.running,false);
   assert.equal(p.latestTranslation,null);assert.equal(p.latestTranscript.sequence,0);
   assert.equal(api.calls.includes('asr:2'),false);
 });
 await test(async()=>{
   let now=0;const api=server();global.fetch=api.fetch;
   api.setHandler((url,options)=>{if(options.method==='POST')now+=url.includes('/translation')?3000:2000;});
   const p=new live.Pipeline(config,bilingual(0),()=>{},()=>now);
   p.update(bilingual(2));while(p.running)await new Promise(r=>setTimeout(r,0));
   const waits=p.report().caption_waits;
   assert.deepEqual(waits.stages.asr.recent.map(e=>e.wait_seconds),[2,7]);
   assert.deepEqual(waits.stages.translation.recent.map(e=>e.wait_seconds),[5,10]);
   assert.equal(waits.stages.asr.mean_seconds,4.5);assert.equal(waits.stages.translation.recent_p95_seconds,10);
   p.update(bilingual(2));await p.retry();assert.equal(p.report().caption_waits.stages.asr.count,2);
   const restored=new live.Pipeline(config,bilingual(2),()=>{},()=>now);await restored.pump();
   assert.equal(restored.report().caption_waits.observed_chunks,0);
   assert.equal(restored.report().caption_waits.stages.translation.count,0);
 });
 await test(async()=>{
   let now=0;const api=server(1);global.fetch=api.fetch;
   api.setHandler((url,options)=>{
     if(options.method==='POST'&&url.includes('/translation')){
       now=5000;const bad=translated(0);bad.source_transcript_sha256='f'.repeat(64);return Response.json(bad);
     }
   });
   const p=new live.Pipeline(config,bilingual(0),()=>{},()=>now);
   p.update(bilingual(1));while(p.running)await new Promise(r=>setTimeout(r,0));
   assert.equal(p.failed,true);assert.equal(p.report().caption_waits.stages.translation.count,0);
   now=9000;api.setHandler(null);await p.retry();
   assert.equal(p.failed,false,p.error);assert.equal(p.report().caption_waits.stages.translation.mean_seconds,9);
 });
 await test(async()=>{
   const api=server(1);let reads=0;
   global.fetch=(url,options={})=>{if(url.includes('/transcript?'))reads++;return api.fetch(url,options);};
   const r=bilingual(1);r.live_plan.summarize_chinese=false;
   const p=new live.Pipeline(config,r,value=>{
     if(value.latestTranscript) value.latestTranscript.result.raw_text='modified view';
   });
   await p.pump();assert.equal(p.failed,false,p.error);assert.equal(reads,0);
   assert.equal(p.latestTranslation.original.result.raw_text,'original');
   const restored=new live.Pipeline(config,r,()=>{});await restored.pump();
   assert.equal(restored.failed,false,restored.error);assert.ok(reads>=1);
 });
 await test(async()=>{
   const api=server(5),order=[];const r=bilingual(5);r.live_plan.summarize_chinese=true;
   global.fetch=(url,options={})=>{
     if(options.method==='POST')order.push(url.includes('/summaries/')?'summary':url.includes('/translation')?'translation':'asr');
     if(url.includes('/summaries?'))return Promise.resolve(Response.json({capture_id:id,language:'en',chunk_count:5,window_chunks:4,
       entries:[{end_sequence:3,state:api.recognized.size>=4?'pending':'missing_transcripts',input_sha256:api.recognized.size>=4?sha:null,summary_sha256:null}]}));
     if(url.includes('/summaries/'))return Promise.resolve(Response.json({}, {status:503}));
     return api.fetch(url,options);
   };
   const p=new live.Pipeline(config,r,()=>{});await p.pump();
   assert.equal(p.failed,false,p.error);assert.equal(p.translations,5);
   assert.deepEqual(order,[...Array.from({length:5},()=>['asr','translation']).flat(),'summary']);
 });
 await test(async()=>{
   const count=720,samples=160000,api=server(count,samples);global.fetch=api.fetch;
   const r=bilingual(count);r.live_plan.summarize_chinese=false;
   r.chunks.forEach((c,i)=>Object.assign(c,{start_sample:i*samples,sample_count:samples,size_bytes:44+2*samples}));
   r.total_samples=count*samples;r.state='completed';
   const p=new live.Pipeline(config,r,()=>{});await p.pump();
   assert.equal(p.failed,false,p.error);assert.equal(p.closed,true);assert.equal(p.translations,720);
   assert.equal(p.report().captured_audio_seconds,7200);assert.equal(p.timings.recent.length,32);
   assert.equal(api.calls.length,1440);await p.retry();assert.equal(api.calls.length,1440);
   const damaged=structuredClone(r);damaged.chunk_count=721;
   assert.throws(()=>live.checkRecord(r,damaged));
 },30000); // Two-hour functional replay remains bounded; no realtime timing claim.
 await test(async()=>{
   const api=server(6),order=[];let p,grew=false;
   const r=bilingual(5);r.live_plan.summarize_chinese=true;
   global.fetch=(url,options={})=>{
     if(options.method==='POST')order.push(url.includes('/summaries/')?'summary':url.includes('/translation')?'translation':'asr');
     if(url.includes('/summaries?')){
       if(!grew && api.recognized.size===5){grew=true;const next=bilingual(6);next.live_plan.summarize_chinese=true;p.update(next);}
       return Promise.resolve(Response.json({capture_id:id,language:'en',chunk_count:6,window_chunks:4,
         entries:[{end_sequence:3,state:'pending',input_sha256:sha,summary_sha256:null}]}));
     }
     if(url.includes('/summaries/'))return Promise.resolve(Response.json({}, {status:503}));
     return api.fetch(url,options);
   };
   p=new live.Pipeline(config,r,()=>{});await p.pump();
   assert.equal(p.failed,false,p.error);assert.equal(p.translations,6);assert.equal(grew,true);
   assert.deepEqual(order,[...Array.from({length:6},()=>['asr','translation']).flat(),'summary']);
 });
 await test(async()=>{
   for (const overlapTranslation of [false,true]) {
     const originalSet=global.setTimeout, originalClear=global.clearTimeout, timers=[];
     global.setTimeout=(cb,ms,...args)=>{if(ms!==1000&&ms!==2000)return originalSet(cb,ms,...args);const t={cb,ms};timers.push(t);return t;};
     global.clearTimeout=t=>{if(t?.cb)t.cancelled=true;else originalClear(t);};
     try {
       const api=server(3);global.fetch=api.fetch;
       api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status:429}):null);
       const r=bilingual(3);r.state='completed';r.live_plan.summarize_chinese=false;
       const p=new live.Pipeline(config,r,()=>{},undefined,{overlapTranslation});await p.pump();
       assert.equal(p.failed,false);assert.equal(p.transcripts,3);assert.equal(p.translations,0);
       assert.equal(p.closed,false);assert.equal(p.report().queue.translation_chunks,3);
       assert.equal(timers.length,1);assert.equal(timers[0].ms,1000);
       assert.equal(p.report().translation_busy_responses,1);
       // Another owner saved the rejected segment before recovery: no repeated POST.
       api.saved.set(0,translated(0));api.setHandler(null);timers[0].cb();
       while(p.running)await new Promise(r=>setImmediate(r));
       assert.equal(p.translations,3);assert.equal(p.closed,true);assert.equal(p.failed,false);
       assert.equal(api.calls.filter(c=>c==='translate:0').length,1);
       assert.equal(p.report().queue.translation_chunks,0);
       assert.equal(p.report().automatic_busy_recoveries,1);assert.equal(timers.length,1);
     } finally {global.setTimeout=originalSet;global.clearTimeout=originalClear;}
   }
 });
 await test(async()=>{
   const originalSet=global.setTimeout, originalClear=global.clearTimeout, timers=[];
   global.setTimeout=(cb,ms,...args)=>{if(ms!==1000&&ms!==2000)return originalSet(cb,ms,...args);const t={cb,ms};timers.push(t);return t;};
   global.clearTimeout=t=>{if(t?.cb)t.cancelled=true;else originalClear(t);};
   try {
     const api=server(3);global.fetch=api.fetch;
     api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status:429}):null);
     const r=bilingual(2);r.live_plan.summarize_chinese=false;
     const p=new live.Pipeline(config,r,()=>{});await p.pump();
     for(let i=0;i<2;i++){assert.equal(timers[i].ms,1000*2**i);timers[i].cb();while(p.running)await new Promise(r=>setImmediate(r));}
     assert.equal(p.busyResponses,3);assert.equal(p.busyRecoveries,2);assert.equal(timers.length,2);
     const grown=bilingual(3);grown.live_plan.summarize_chinese=false;p.update(grown);
     while(p.running)await new Promise(r=>setImmediate(r));
     assert.equal(p.transcripts,3);assert.equal(p.busyResponses,3);assert.equal(timers.length,2);
     assert.equal(p.failed,false);assert.ok(p.stageErrors.translation);
     api.setHandler(null);await p.retry();assert.equal(p.translations,3);assert.equal(p.busyRecoveries,0);
   } finally {global.setTimeout=originalSet;global.clearTimeout=originalClear;}
 });
 await test(async()=>{
   const originalSet=global.setTimeout, originalClear=global.clearTimeout, timers=[];
   global.setTimeout=(cb,ms,...args)=>{if(ms!==1000&&ms!==2000)return originalSet(cb,ms,...args);const t={cb,ms};timers.push(t);return t;};
   global.clearTimeout=t=>{if(t?.cb)t.cancelled=true;else originalClear(t);};
   try {
     const api=server();global.fetch=api.fetch;
     api.setHandler((url,options)=>url.includes('/translation')&&options.method==='POST'?Response.json({}, {status:429}):null);
     const p=new live.Pipeline(config,bilingual(),()=>{});await p.pump();p.cancel();
     assert.equal(timers[0].cancelled,true);timers[0].cb();
     assert.equal(p.busyRecoveries,0);assert.equal(p.running,false);assert.equal(p.busyTimer,null);
   } finally {global.setTimeout=originalSet;global.clearTimeout=originalClear;}
 });
 console.log(`${passed} live checks passed`);
})().catch(error=>{console.error(error);process.exitCode=1;});

'use strict';
const assert = require('node:assert/strict');
const {webcrypto} = require('node:crypto');
const {createHash} = require('node:crypto');
global.crypto ??= webcrypto;
const exportsClient = require('../../src/lecture_copilot/web/classroom-review-export-client.js');
const {Reader, playback, historyEntries, segmentPage} = require('../../src/lecture_copilot/web/classroom-live-review-client.js');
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
function server(count=2) {
  const recognized=new Set(), saved=new Map(), calls=[], skipped=new Map();
  let handler=null;
  const fetch=async(url,options={})=>{
    if(url.includes('/transcripts?'))return Response.json({capture_id:id,language:'en',chunk_count:count,
      completed:[...recognized].sort().map(sequence=>({sequence,source_sha256:sha,result_sha256:sha}))});
    if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:count,window_chunks:4,entries:[]});
    if(url.includes('/translations?'))return Response.json({capture_id:id,language:'en',chunk_count:count,
      entries:Array.from({length:count},(_,sequence)=>({sequence,state:saved.has(sequence)?'completed':recognized.has(sequence)?skipped.get(sequence)??'pending':'missing_transcript',
        source_transcript_sha256:recognized.has(sequence)?sha:null,translation_sha256:saved.get(sequence)?.translation_sha256??null}))});
    const sequence=Number(url.match(/chunks\/(\d+)/)[1]);
    if(options.method==='POST')calls.push(`${url.includes('/translation')?'translate':'asr'}:${sequence}`);
    if(handler){const response=await handler(url,options,sequence);if(response)return response;}
    if(url.includes('/transcript')){if(options.method==='POST')recognized.add(sequence);return Response.json(receipt(sequence));}
    if(options.method==='POST'){assert.equal(JSON.parse(options.body).source_transcript_sha256,sha);saved.set(sequence,translated(sequence));}
    return Response.json(saved.get(sequence));
  };
  return {recognized,saved,calls,skipped,fetch,setHandler(fn){handler=fn;}};
}
const config = {captures_url:'/api/v1/captures',asr_timeout_seconds:90,summary_timeout_seconds:90,translation_timeout_seconds:60};

function summary(end=3) {
 const sources=Array.from({length:4},(_,sequence)=>({sequence,start_sample:sequence*480000,sample_count:480000,audio_sha256:sha,transcript_sha256:sha,detected_language:'en',timestamp_recovery:false}));
 const segments=sources.map(s=>({id:`${s.sequence}:0`,sequence:s.sequence,segment_index:0,start_seconds:0,end_seconds:1,text:'original'}));
 return {capture_id:id,requested_language:'en',end_sequence:end,summary_sha256:'b'.repeat(64),
 source:{policy:'cited-window-v1',capture_id:id,requested_language:'en',end_sequence:end,sources,segments},
 output:{input_sha256:sha,request_sha256:sha,engine:'fixture',model_name:'fixture',inference_seconds:0,draft:{points:[{text:'中文摘要',citations:['0:0','3:0']}]}}};
}
function summaryServer() {
 const api=server(4);[0,1,2,3].forEach(i=>api.recognized.add(i));
 const value=summary();let damaged=false;
 global.fetch=async(url,options)=>{
   assert.notEqual(options.method,'POST');
   if(url.includes('/summaries?'))return Response.json({capture_id:id,language:'en',chunk_count:4,window_chunks:4,
     entries:[{end_sequence:3,state:'completed',input_sha256:sha,summary_sha256:'b'.repeat(64)}]});
   if(url.includes('/summaries/3')){const r=structuredClone(value);if(damaged)r.source.segments[0].text='invented';return Response.json(r);}
   return api.fetch(url,options);
 };
 return {api,setDamaged(){damaged=true;}};
}
let passed=0;
async function test(fn){await fn();passed++;}
(async()=>{
 await test(async()=>{
   const api=server();global.fetch=async(url,options)=>{assert.notEqual(options.method,'POST');return api.fetch(url,options);};
   [0,1].forEach(i=>api.recognized.add(i));api.saved.set(0,translated(0));
   const reader=new Reader(config,bilingual(),()=>{});await reader.refresh();
   assert.equal(reader.entries.length,2);await reader.open('0');
   assert.equal(reader.value.original.sequence,0);assert.equal(reader.value.translation.sequence,0);
   await reader.open('1');assert.equal(reader.value.translation,null);assert.equal(reader.value.translationState,'pending');
   assert.deepEqual(api.calls,[]);
 });
 await test(async()=>{
   const api=server(),r=record(2);r.live_plan.summarize_chinese=false;api.recognized.add(0);
   global.fetch=async(url,options)=>{assert.ok(!url.includes('translation')&&!url.includes('summar'));return api.fetch(url,options);};
   const reader=new Reader(config,r,()=>{});await reader.refresh();await reader.open('0');
   assert.equal(reader.value.translation,null);assert.equal(reader.entries.length,1);assert.deepEqual(api.calls,[]);
   await reader.open('0');assert.equal(reader.value.original.sequence,0);
 });
 await test(async()=>{
   const api=summaryServer();const reader=new Reader(config,record(4),()=>{});
   await reader.refresh('summary');await reader.open('3');
   assert.equal(reader.value.summary.end_sequence,3);assert.equal(reader.value.summary.source.segments.length,4);
   api.setDamaged();await reader.open('3');assert.equal(reader.value,null);assert.match(reader.error,/原句与完整转录/);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);api.saved.set(0,translated(0));global.fetch=api.fetch;
   const reader=new Reader(config,bilingual(1),()=>{});await reader.refresh();
   api.setHandler(url=>{if(url.includes('/transcript?')){const r=receipt(0);r.result_sha256='f'.repeat(64);return Response.json(r);}});
   await reader.open('0');assert.equal(reader.value,null);assert.match(reader.error,/原文回执/);
   api.setHandler(null);api.saved.get(0).result.source_text='different';await reader.open('0');
   assert.equal(reader.value,null);assert.ok(reader.error);assert.deepEqual(api.calls,[]);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();
   let release,began;const ready=new Promise(resolve=>{began=resolve;});
   api.setHandler(async url=>{if(url.includes('/transcript?')){began();await new Promise(resolve=>{release=resolve;});return Response.json(receipt(0));}});
   const run=reader.open('0');await ready;reader.cancel();release();await run;
   assert.equal(reader.value,null);assert.equal(reader.active,false);assert.equal(reader.error,'');
   api.setHandler(null);await reader.open('0');assert.equal(reader.value.original.sequence,0);
 });
 await test(async()=>{
   const api=server(2);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();await reader.open('0');
   const frozen=reader.value;reader.update(record(2));api.recognized.add(1);
   assert.equal(reader.value,frozen);assert.equal(reader.entries.length,1);
   await reader.refresh();assert.equal(reader.entries.length,2);assert.equal(reader.value,null);
   assert.throws(()=>reader.update({...record(2),capture_id:'other'}));
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();
   let release,began;const ready=new Promise(resolve=>{began=resolve;});
   api.setHandler(async url=>{if(url.includes('/transcript?')){began();await new Promise(resolve=>{release=resolve;});return Response.json(receipt(0));}});
   const old=reader.open('0');await ready;api.setHandler(null);await reader.refresh();release();await old;
   assert.equal(reader.value,null);assert.equal(reader.error,'');assert.equal(reader.entries.length,1);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=async(url,options)=>{
     if(url.includes('/translations?'))return Response.json({capture_id:id,language:'en',chunk_count:1,entries:[{sequence:0,state:'pending',source_transcript_sha256:'f'.repeat(64),translation_sha256:null}]});
     return api.fetch(url,options);
   };
   const reader=new Reader(config,bilingual(1),()=>{});await reader.refresh();
   assert.equal(reader.entries.length,0);assert.match(reader.error,/进度不一致/);
   global.fetch=api.fetch;await reader.refresh();assert.equal(reader.entries.length,1);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   api.setHandler(url=>{if(url.includes('/transcript?')){const r=receipt(0);r.result.raw_text='';r.result.segments=[];return Response.json(r);}});
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();await reader.open('0');
   assert.equal(reader.value.original.result.raw_text,'');assert.equal(reader.error,'');
 });
 await test(async()=>{
   const value={mode:'text',record:record(2),original:receipt(1)};
   value.original.result.segments[0].start_seconds=1.5;
   value.original.result.segments[0].end_seconds=2.5;
   assert.deepEqual(playback(value,1,0),{capture_id:id,sequence:1,seconds:1.5,audio_sha256:sha});
   assert.equal(playback(value,1).seconds,0);
   assert.throws(()=>playback(value,0,0),/音频段不一致/);
   assert.throws(()=>playback(value,1,1),/原句来源/);
   assert.throws(()=>playback(value,-1),/音频来源/);
 });
 await test(async()=>{
   const value={mode:'summary',record:record(4),summary:summary()};
   value.summary.source.segments[3].start_seconds=0.5;
   assert.deepEqual(playback(value,3,0),{capture_id:id,sequence:3,seconds:0.5,audio_sha256:sha});
   assert.throws(()=>playback(value,3,1),/原句来源/);
   value.summary.source.sources[3].audio_sha256='f'.repeat(64);
   assert.throws(()=>playback(value,3,0),/摘要音频来源/);
 });
 await test(async()=>{
   const value={mode:'text',record:record(1),original:receipt(0)};
   const s=value.original.result.segments[0];s.start_seconds=30.5;s.end_seconds=30.8;
   assert.equal(playback(value,0,0),null);
   assert.equal(playback(value,0).seconds,0);
   s.start_seconds=30;s.end_seconds=30;assert.equal(playback(value,0,0).seconds,30);
   s.start_seconds=NaN;assert.throws(()=>playback(value,0,0),/时间无效/);
 });
 await test(async()=>{
   const value={mode:'text',record:record(1),original:receipt(0)};
   value.original.result.source.sha256='f'.repeat(64);
   assert.throws(()=>playback(value,0,0),/音频段不一致/);
   value.original=receipt(0);value.original.result.segments=[];value.original.result.raw_text='';
   assert.equal(playback(value,0).seconds,0);
   assert.throws(()=>playback(value,0,0),/原句来源/);
 });
 await test(async()=>{
   const r=record(5,'completed'),entries=Array.from({length:5},(_,sequence)=>({sequence,key:String(sequence)}));
   const before=JSON.stringify(entries);
   assert.deepEqual(historyEntries(r,'text',entries,{start_seconds:30,end_seconds:60}).map(e=>e.key),['1']);
   assert.deepEqual(historyEntries(r,'text',entries,{start_seconds:29.9,end_seconds:30.1}).map(e=>e.key),['0','1']);
   assert.equal(historyEntries(r,'text',entries).length,5);assert.equal(JSON.stringify(entries),before);
   const windows=[{end_sequence:3,key:'3'},{end_sequence:4,key:'4'}];
   assert.deepEqual(historyEntries(r,'summary',windows,{start_seconds:120,end_seconds:121}).map(e=>e.key),['4']);
   assert.equal(historyEntries(r,'summary',windows,{start_seconds:119,end_seconds:121}).length,2);
 });
 await test(async()=>{
   const r=record(1),entries=[{sequence:0,key:'0'}];
   for(const range of [{start_seconds:-1,end_seconds:2},{start_seconds:2,end_seconds:2},
     {start_seconds:0,end_seconds:31},{start_seconds:NaN,end_seconds:3},{start_seconds:0,end_seconds:Infinity}]) {
     assert.throws(()=>historyEntries(r,'text',entries,range),/有效课堂时间/);
   }
   assert.throws(()=>historyEntries(r,'other',entries));
   assert.throws(()=>historyEntries(r,'text',[{sequence:100,key:'100'}]));
   assert.deepEqual(historyEntries(r,'text',[],null),[]);
 });
 await test(async()=>{
   const value={mode:'text',record:record(2),original:receipt(1)};
   value.original.result.segments=[{start_seconds:0,end_seconds:2,text:' depreciation [.*] 中文 '},
     {start_seconds:2,end_seconds:4,text:'DEPRECIATION'},
     {start_seconds:4,end_seconds:6,text:'not a match'}];
   const before=JSON.stringify(value);
   assert.deepEqual(segmentPage(value,'  DePrEcIaTiOn  ').hits.map(h=>h.segment_index),[0,1]);
   assert.equal(segmentPage(value,'[.*]').hits[0].segment_index,0);
   assert.equal(segmentPage(value,'中文').hits[0].segment_index,0);
   assert.equal(segmentPage(value,'unknown').total,0);
   assert.equal(JSON.stringify(value),before);
   assert.equal(segmentPage(value,'depreciation',{start_seconds:32,end_seconds:33}).hits[0].segment_index,1);
   assert.equal(segmentPage(value,'',{start_seconds:31.5,end_seconds:32.5}).total,2);
   const target=playback(value,1,segmentPage(value,'not a match').hits[0].segment_index);
   assert.equal(target.seconds,4);assert.equal(target.sequence,1);
 });
 await test(async()=>{
   const value={mode:'text',record:record(1),original:receipt(0)};
   value.original.result.segments=Array.from({length:101},(_,i)=>({start_seconds:0,end_seconds:1,text:i%2?'x':'target'}));
   let page=segmentPage(value,'target');assert.equal(page.total,51);assert.equal(page.hits.length,50);
   page=segmentPage(value,'target',null,50);assert.equal(page.hits.length,1);assert.equal(page.hits[0].segment_index,100);
   assert.equal(segmentPage(value,'😀'.repeat(120)).total,0);
   assert.throws(()=>segmentPage(value,'😀'.repeat(121)),/120/);
   assert.throws(()=>segmentPage(value,'',null,-1));assert.throws(()=>segmentPage(value,'',null,0.5));
   assert.throws(()=>segmentPage({mode:'summary'},''));
 });
 await test(async()=>{
   const value={mode:'text',record:record(2),original:receipt(1)};
   value.original.result.segments=[{start_seconds:0,end_seconds:0,text:'zero'}];
   assert.equal(segmentPage(value,'',{start_seconds:30,end_seconds:31}).total,1);
   assert.equal(segmentPage(value,'',{start_seconds:29,end_seconds:30}).total,0);
   value.original.result.segments=[];assert.deepEqual(segmentPage(value).hits,[]);
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);api.saved.set(0,translated(0));
   global.fetch=async(url,options)=>{assert.notEqual(options.method,'POST');return api.fetch(url,options);};
   const reader=new Reader(config,bilingual(1),()=>{});await reader.refresh();await reader.open('0');
   global.fetch=()=>assert.fail('export must not fetch');
   const before=JSON.stringify(reader.value);
   const bundle=await exportsClient.bundle(reader.value);
   assert.equal(bundle.scope,'whole_audio_chunk');assert.equal(bundle.audio_included,false);
   assert.equal(bundle.inference_performed,false);assert.equal(bundle.capture_snapshot.state,'open');
   assert.equal(bundle.translation_alignment,'whole-audio-chunk-v1');assert.equal(bundle.translation_receipt.result.translated_text,'中文');
   assert.equal(bundle.original_receipts[0].result.raw_text,'original');
   const json=await exportsClient.file(reader.value,'json');assert.deepEqual(JSON.parse(json.content),bundle);
   const txt=await exportsClient.file(reader.value,'txt');assert.match(txt.content,/完整识别原文/);assert.match(txt.content,/中文/);
   assert.equal(JSON.stringify(reader.value),before);bundle.original_receipts[0].result.raw_text='edited';assert.equal(reader.value.original.result.raw_text,'original');
 });
 await test(async()=>{
   summaryServer();const reader=new Reader(config,record(4),()=>{});await reader.refresh('summary');await reader.open('3');
   assert.equal(reader.value.originals.length,4);global.fetch=()=>assert.fail('export must reuse checked sources');
   const bundle=await exportsClient.bundle(reader.value,{time_range:{start_seconds:0,end_seconds:1}});
   assert.equal(bundle.scope,'whole_summary_window');assert.equal(bundle.original_receipts.length,4);
   assert.deepEqual(bundle.summary_receipt.output.draft.points[0].citations,['0:0','3:0']);
   const txt=await exportsClient.file(reader.value,'txt');assert.match(txt.content,/原句 3:0/);assert.match(txt.content,/完整窗口原文/);
   const damaged=structuredClone(reader.value);damaged.originals[3].result.raw_text='wrong';
   await assert.rejects(exportsClient.bundle(damaged));
   const orphan=structuredClone(reader.value);orphan.summary.output.draft.points[0].citations=['7:0'];
   await assert.rejects(exportsClient.bundle(orphan));
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();await reader.open('0');
   const value=reader.value;value.original.result.segments=Array.from({length:101},(_,i)=>({start_seconds:i*30/101,end_seconds:(i+1)*30/101,text:i%2?' other ':' TARGET '}));
   value.original.result.raw_text=value.original.result.segments.map(s=>s.text).join('');
   const bundle=await exportsClient.bundle(value,{matches:true,query:' target '});
   assert.equal(bundle.selection.total,51);assert.equal(bundle.selection.segments.at(-1).segment_index,100);
   assert.equal(bundle.original_receipts[0].result.segments.length,101);
   const file=await exportsClient.file(value,'txt',{matches:true,query:'target',time_range:{start_seconds:29.5,end_seconds:30}});
   assert.match(file.content,/原句 0:100/);assert.match(file.content,/未提供句级译文/);
   await assert.rejects(exportsClient.bundle(value,{matches:true,query:'not found'}));
   await assert.rejects(exportsClient.bundle(value,{matches:true,query:'x'.repeat(121)}));
 });
 await test(async()=>{
   const api=server(1);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(1),()=>{});await reader.refresh();await reader.open('0');
   const bad=structuredClone(reader.value);bad.entry.result_sha256='f'.repeat(64);
   await assert.rejects(exportsClient.bundle(bad));
   const abort=new AbortController();abort.abort();await assert.rejects(exportsClient.file(reader.value,'txt',{},abort.signal),e=>e.name==='AbortError');
   await assert.rejects(exportsClient.file(reader.value,'html'));
   await assert.rejects(exportsClient.bundle(reader.value,{time_range:{start_seconds:0,end_seconds:31}}));
   const empty=structuredClone(reader.value);empty.original.result.raw_text='';empty.original.result.segments=[];
   const file=await exportsClient.file(empty,'txt');assert.match(file.content,/未开启自动翻译/);
   await assert.rejects(exportsClient.bundle(empty,{matches:true}));
 });
 await test(async()=>{
   const api=server(2);api.recognized.add(0);global.fetch=api.fetch;
   const reader=new Reader(config,record(2),()=>{});await reader.refresh();await reader.open('0');
   await assert.rejects(exportsClient.bundle(reader.value,{time_range:{start_seconds:30,end_seconds:31}}));
   const value=structuredClone(reader.value);value.record.title='标题'.repeat(5000000);
   await assert.rejects(exportsClient.file(value,'json'),/16 MiB/);
 });
 console.log(`${passed} live review checks passed`);
})().catch(error=>{console.error(error);process.exitCode=1;});

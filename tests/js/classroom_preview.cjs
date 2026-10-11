"use strict";
const assert=require('node:assert/strict'),fs=require('node:fs');
global.window={};global.location={href:'https://classroom.example/',origin:'https://classroom.example'};
if (!global.crypto) global.crypto=require('node:crypto').webcrypto;
new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8'))();
const Preview=window.LectureClassroomPreviewClient;
async function sha(bytes){return Buffer.from(await crypto.subtle.digest('SHA-256',bytes)).toString('hex');}
function item(count=48000,start=0){return {start_sample:start,sample_count:count,blob:new Blob([new Uint8Array(44+count*2)])};}
async function result(url,options){
 const u=new URL(url),count=(options.body.size-44)/2,text='Hello <script>PRIVATE</script>';
 return {scope:'provisional-caption-v1',stable:false,start_sample:Number(u.searchParams.get('start_sample')),sample_count:count,
  transcription:{source:{filename:'preview.wav',size_bytes:options.body.size,sha256:await sha(await options.body.arrayBuffer())},
   duration_seconds:count/16000,language:'en',raw_text:text,segments:[{start_seconds:0,end_seconds:1,text}],corrected_text:null},
  translation_status:'completed',translation:{source_text:text,source_sha256:await sha(new TextEncoder().encode(text)),
   translated_text:'临时中文',chunks:[{source_text:text,translated_text:'临时中文'}]}};
}
let passed=0;
async function test(name,run){await run();passed++;console.log(name);}
(async()=>{
 await test('growing same-start windows accepted with exact audio and translation binding',async()=>{
  const states=[],calls=[];global.fetch=async(url,o)=>{calls.push(o);return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s));
  await p.submit(item());await p.submit(item(96000));
  assert.equal(calls.length,2);assert.equal(states.filter(s=>s.status==='completed').length,2);
  assert.equal(calls[0].credentials,'same-origin');assert.equal(calls[0].redirect,'error');
  assert.equal(states.at(-1).value.transcription.raw_text,'Hello <script>PRIVATE</script>');
 });
 await test('one in-flight request, no queued stale preview',async()=>{
  let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r);let calls=0;
  global.fetch=async(url,o)=>{calls++;entered();await gate;return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,()=>{}),flight=p.submit(item());await started;
  await p.submit(item(96000));assert.equal(calls,1);release();await flight;assert.equal(calls,1);
 });
 for(const mode of ['cancel','confirm'])await test(`${mode} suppresses response already in flight`,async()=>{
  for(const failed of [false,true]) {
  let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),states=[];
  global.fetch=async(url,o)=>{entered();await gate;if(failed)throw new Error('late network failure');return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s)),flight=p.submit(item());await started;
  if(mode==='cancel')p.cancel();else p.confirm(240000);
  release();await flight;assert.equal(states.filter(s=>s.status==='completed').length,0);
  assert.equal(states.at(-1).status,mode==='cancel'?'stopped':'confirmed');
  }
 });
 for(const damage of ['audio_sha','start','stable','translation','correction','size','text','status'])await test(`reject ${damage} mismatch`,async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);
   if(damage==='audio_sha')r.transcription.source.sha256='f'.repeat(64);
   if(damage==='start')r.start_sample++;
   if(damage==='stable')r.stable=true;
   if(damage==='translation')r.translation.source_text='wrong';
   if(damage==='correction')r.transcription.corrected_text='invented';
   if(damage==='size')r.transcription.source.size_bytes++;
   if(damage==='text')r.transcription.segments[0].text='different';
   if(damage==='status')r.translation_status='not_requested';
   return Response.json(r);};
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s));await p.submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('busy preview skipped, future window works without archive fallback',async()=>{
  const states=[];let calls=0;global.fetch=async(url,o)=>++calls===1?new Response('',{status:429}):Response.json(await result(url,o));
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s));await p.submit(item());await p.submit(item(96000));
  assert.equal(calls,2);assert.equal(states.at(-1).status,'completed');
 });
 await test('cross-origin address and oversize or stale inputs rejected',async()=>{
  assert.throws(()=>new Preview('https://other.example/api',true,()=>{}));let calls=0;
  global.fetch=async()=>{calls++;throw Error('unreachable');};const p=new Preview('/api/v1/audio/preview',true,()=>{});
  await p.submit(item(144001));p.confirm(240000);await p.submit(item());assert.equal(calls,0);
 });
 await test('oversized response bounded and never rendered',async()=>{
  const states=[];global.fetch=async()=>new Response('x'.repeat(3*1024*1024+1));
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s));await p.submit(item());assert.equal(states.at(-1).status,'unavailable');
 });
 function frames(final) {
  const initial=structuredClone(final);initial.translation=null;initial.translation_status='not_requested';
  return [{event:'transcript',value:initial},{event:'completed',value:final}];
 }
 function streaming(parts,split=false,terminate=true) {
  const bytes=new TextEncoder().encode(parts.map(x=>JSON.stringify(x)).join('\n')+(terminate?'\n':''));
  return new Response(new ReadableStream({start(c){
   if(split)for(const byte of bytes)c.enqueue(new Uint8Array([byte]));else c.enqueue(bytes);c.close();
  }}),{headers:{'Content-Type':'application/x-ndjson'}});
 }
 await test('English arrives before gated translation, no second job queued',async()=>{
  let release,seen;const gate=new Promise(r=>release=r),first=new Promise(r=>seen=r),states=[];let calls=0;
  global.fetch=async(url,o)=>{calls++;assert.equal(new URL(url).searchParams.get('stream'),'true');
   const parts=frames(await result(url,o));
   return new Response(new ReadableStream({async start(c){
    c.enqueue(new TextEncoder().encode(JSON.stringify(parts[0])+'\n'));await gate;
    c.enqueue(new TextEncoder().encode(JSON.stringify(parts[1])+'\n'));c.close();
   }}),{headers:{'Content-Type':'application/x-ndjson'}});
  };
  const p=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='translating')seen();});
  const flight=p.submit(item());await first;
  assert.equal(states.at(-1).value.translation,null);assert.equal(p.inFlight,true);
  await p.submit(item(96000));assert.equal(calls,1);
  release();await flight;assert.equal(states.at(-1).status,'completed');
  assert.equal(states.at(-1).value.translation.translated_text,'临时中文');
 });
 await test('UTF-8 and newline frames may split at every byte',async()=>{
  const states=[];global.fetch=async(url,o)=>streaming(frames(await result(url,o)),true);
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.deepEqual(states.map(s=>s.status),['pending','translating','completed']);
  assert.equal(states.at(-1).value.translation.translated_text,'临时中文');
 });
 for(const damage of ['missing','reverse','third','changed','hash','event','unterminated'])
  await test(`reject staged ${damage}`,async()=>{
   const states=[];global.fetch=async(url,o)=>{const parts=frames(await result(url,o));
    if(damage==='missing')parts.pop();if(damage==='reverse')parts.reverse();
    if(damage==='third')parts.push(parts[1]);
    if(damage==='changed')parts[1].value.transcription.segments[0].start_seconds=0.1;
    if(damage==='hash')parts[0].value.transcription.source.sha256='f'.repeat(64);
    if(damage==='event')parts[1].event='anything';
    return streaming(parts,false,damage!=='unterminated');
   };
   await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
   assert.equal(states.some(s=>s.status==='completed'),false);assert.equal(states.at(-1).status,'unavailable');
   if(damage==='hash')assert.equal(states.some(s=>s.status==='translating'),false);
  });
 for(const mode of ['cancel','confirm'])await test(`staged ${mode} suppresses late Chinese`,async()=>{
  let release,seen;const gate=new Promise(r=>release=r),first=new Promise(r=>seen=r),states=[];
  global.fetch=async(url,o)=>{const parts=frames(await result(url,o));
   return new Response(new ReadableStream({async start(c){
    c.enqueue(new TextEncoder().encode(JSON.stringify(parts[0])+'\n'));await gate;
    c.enqueue(new TextEncoder().encode(JSON.stringify(parts[1])+'\n'));c.close();
   }}),{headers:{'Content-Type':'application/x-ndjson'}});
  };
  const p=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='translating')seen();});
  const flight=p.submit(item());await first;
  if(mode==='cancel')p.cancel();else p.confirm(240000);release();await flight;
  assert.equal(states.at(-1).status,mode==='cancel'?'stopped':'confirmed');
  assert.equal(states.some(s=>s.status==='completed'),false);
 });
 await test('staged cumulative decoded response remains bounded',async()=>{
  const states=[];global.fetch=async()=>new Response(new ReadableStream({start(c){
   c.enqueue(new Uint8Array(3*1024*1024+1));c.close();
  }}),{headers:{'Content-Type':'application/x-ndjson'}});
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 console.log(`passed ${passed}`);
})().catch(e=>{console.error(e);process.exit(1);});

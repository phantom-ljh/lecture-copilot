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
 function wavBlob(pcm) {
  const header=new ArrayBuffer(44),v=new DataView(header);
  const label=(at,text)=>{for(let i=0;i<text.length;i++)v.setUint8(at+i,text.charCodeAt(i));};
  label(0,'RIFF');v.setUint32(4,36+pcm.length,true);label(8,'WAVE');label(12,'fmt ');
  v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,16000,true);
  v.setUint32(28,32000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);label(36,'data');v.setUint32(40,pcm.length,true);
  return new Blob([header,pcm],{type:'audio/wav'});
 }
 function audioItem(count,start=0,damage=false) {
  const pcm=new Uint8Array(count*2),view=new DataView(pcm.buffer);
  for(let i=0;i<count;i++)view.setInt16(i*2,1+Math.floor((start+i)/48000),true);
  if(damage)pcm[0]^=7;
  return {sample_count:count,start_sample:start,blob:wavBlob(pcm)};
 }
 function deltaServer(calls,conflicts=0) {
  let cached=null;
  return async(url,o)=>{
   const u=new URL(url),start=Number(u.searchParams.get('start_sample'));
   calls.push({size:o.body.size,delta:u.searchParams.has('base_sha256'),session:u.searchParams.get('preview_session')});
   const uploaded=new Uint8Array(await o.body.arrayBuffer());let blob=o.body;
   if(u.searchParams.has('base_sha256')) {
    if(conflicts>0){conflicts--;return new Response('',{status:409});}
    assert.equal(u.searchParams.get('base_sha256'),cached.hash);
    assert.equal(Number(u.searchParams.get('delta_start_sample')),cached.end);
    const old=cached.bytes.subarray(44+(start-cached.start)*2),pcm=new Uint8Array(old.length+uploaded.length-44);
    pcm.set(old);pcm.set(uploaded.subarray(44),old.length);blob=wavBlob(pcm);
   }
   const bytes=new Uint8Array(await blob.arrayBuffer()),hash=await sha(bytes);
   assert.equal(hash,u.searchParams.get('window_sha256'));
   cached={bytes,hash,start,end:start+(bytes.length-44)/2};
   return Response.json(await result(url,{body:blob}));
  };
 }
 await test('incremental growth and rolling window only upload new three seconds',async()=>{
  const calls=[],states=[];global.fetch=deltaServer(calls);
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  for(const [count,start] of [[48000,0],[96000,0],[144000,0],[144000,48000],[144000,96000]])
   await p.submit(audioItem(count,start));
  assert.deepEqual(calls.map(c=>c.size),Array(5).fill(96044));
  assert.deepEqual(calls.map(c=>c.delta),[false,true,true,true,true]);
  assert.equal(new Set(calls.map(c=>c.session)).size,1);
  assert.equal(states.filter(s=>s.status==='completed').length,5);
  p.cancel();assert.equal(p.uploadBaseline,null);
 });
 await test('expired base resends full current window once and resynchronizes',async()=>{
  const calls=[],states=[];global.fetch=deltaServer(calls,1);
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  await p.submit(audioItem(48000));await p.submit(audioItem(96000));await p.submit(audioItem(144000));
  assert.deepEqual(calls.map(c=>c.size),[96044,96044,192044,96044]);
  assert.deepEqual(calls.map(c=>c.delta),[false,true,false,true]);
  assert.equal(states.filter(s=>s.status==='completed').length,3);
 });
 await test('overlap mismatch and gaps force full uploads',async()=>{
  const calls=[],states=[];global.fetch=deltaServer(calls);
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  await p.submit(audioItem(48000));await p.submit(audioItem(96000,0,true));await p.submit(audioItem(48000,144000));
  assert.deepEqual(calls.map(c=>c.delta),[false,false,false]);
  assert.deepEqual(calls.map(c=>c.size),[96044,192044,96044]);
  assert.equal(states.filter(s=>s.status==='completed').length,3);
 });
 await test('full retry failure does not create an infinite request loop',async()=>{
  const calls=[],states=[];let phase=0;const server=deltaServer(calls);
  global.fetch=async(url,o)=>{if(phase++===0)return server(url,o);calls.push({size:o.body.size});return new Response('',{status:409});};
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  await p.submit(audioItem(48000));await p.submit(audioItem(96000));
  assert.equal(calls.length,3);assert.equal(states.at(-1).status,'unavailable');assert.equal(p.uploadBaseline,null);
 });
 await test('stop during delta conflict suppresses full retry',async()=>{
  const calls=[],states=[];const server=deltaServer(calls);let p;
  global.fetch=async(url,o)=>{if(calls.length===0)return server(url,o);calls.push({size:o.body.size});p.cancel();return new Response('',{status:409});};
  p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  await p.submit(audioItem(48000));await p.submit(audioItem(96000));
  assert.equal(calls.length,2);assert.equal(states.at(-1).status,'stopped');assert.equal(p.uploadBaseline,null);
 });
 await test('older crypto capability uses full uploads without failing preview',async()=>{
  const original=crypto.randomUUID,calls=[],states=[];
  try {
   crypto.randomUUID=undefined;
   global.fetch=async(url,o)=>{assert.equal(new URL(url).searchParams.has('preview_session'),false);calls.push(o.body.size);return Response.json(await result(url,o));};
   const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
   await p.submit(audioItem(48000));await p.submit(audioItem(96000));
   assert.equal(p.incremental,false);assert.deepEqual(calls,[96044,192044]);
   assert.equal(states.filter(s=>s.status==='completed').length,2);
  } finally { crypto.randomUUID=original; }
 });
 async function aligned(url,o,expected,prior,count=0) {
  const r=await result(url,{body:expected.blob});
  r.transcription.words=[{text:'Hello',start_seconds:0.3,end_seconds:0.6,probability:0.9},
   {text:' <script>PRIVATE</script>',start_seconds:0.7,end_seconds:1,probability:0.9}];
  r.agreement={policy:'two-window-prefix-v1',matched_word_count:count,
   consistent_prefix:count===2?r.transcription.raw_text:'',pending_text:count===2?'':r.transcription.raw_text,
   previous_source_sha256:prior?.transcription.source.sha256??null,
   previous_text_sha256:prior?await sha(new TextEncoder().encode(prior.transcription.raw_text)):null};
  return r;
 }
 await test('word agreement is independently checked and prior receipt acknowledged',async()=>{
  const inputs=[audioItem(48000),audioItem(96000)],states=[];let previous,index=0;
  global.fetch=async(url,o)=>{
   if(previous){assert.equal(new URL(url).searchParams.get('previous_source_sha256'),previous.transcription.source.sha256);
    assert.equal(new URL(url).searchParams.get('previous_text_sha256'),await sha(new TextEncoder().encode(previous.transcription.raw_text)));}
   const r=await aligned(url,o,inputs[index++],previous,previous?2:0);previous=r;return Response.json(r);
  };
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  for(const i of inputs)await p.submit(i);
  assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.agreement.matched_word_count,2);
  assert.equal(states.at(-1).value.agreement.consistent_prefix,previous.transcription.raw_text);
  p.cancel();assert.equal(p.hypothesis,null);
 });
 for(const damage of ['word_text','range','probability','prior','count','prefix','no_evidence'])
  await test(`reject aligned ${damage}`,async()=>{
   const inputs=[audioItem(48000),audioItem(96000)],states=[];let previous,index=0;
   global.fetch=async(url,o)=>{const r=await aligned(url,o,inputs[index++],previous,previous?2:0);
    if(previous){
     if(damage==='word_text')r.transcription.words[0].text='invented';
     if(damage==='range')r.transcription.words[0].end_seconds=7;
     if(damage==='probability')r.transcription.words[0].probability=2;
     if(damage==='prior')r.agreement.previous_source_sha256='f'.repeat(64);
     if(damage==='count')r.agreement.matched_word_count=1;
     if(damage==='prefix')r.agreement.consistent_prefix='invented';
     if(damage==='no_evidence'){r.agreement.previous_source_sha256=null;r.agreement.previous_text_sha256=null;}
    }
    previous=r;return Response.json(r);
   };
   const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
   for(const i of inputs)await p.submit(i);
   assert.equal(states.at(-1).status,'unavailable');assert.equal(states.filter(s=>s.status==='completed').length,1);
  });
 await test('unacknowledged lost server hypothesis may reset evidence without blocking preview',async()=>{
  const inputs=[audioItem(48000),audioItem(96000)],states=[];let index=0;
  global.fetch=async(url,o)=>Response.json(await aligned(url,o,inputs[index++],null,0));
  const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true);
  for(const i of inputs)await p.submit(i);
  assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.agreement.matched_word_count,0);
 });
 await test('staged translation cannot change agreement evidence',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await aligned(url,o,item(),null,0),parts=frames(r);
   parts[1].value.agreement.pending_text='changed';return streaming(parts);
  };
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');assert.equal(states.some(s=>s.status==='completed'),false);
 });
 await test('reject invalid reuse metadata',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.transcription_reused='true';return Response.json(r);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('staged frames preserve reuse metadata',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o),parts=frames(r);
   parts[0].value.transcription_reused=false;parts[1].value.transcription_reused=true;return streaming(parts);
  };
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('latest-only retains one newest window and immediately drains after completion',async()=>{
  let release,entered,complete;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),done=new Promise(r=>complete=r),calls=[];
  global.fetch=async(url,o)=>{calls.push(o.body.size);if(calls.length===1){entered();await gate;}return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>{if(s.status==='completed'&&s.value.sample_count===144000)complete();},false,true);
  const flight=p.submit(item());await started;
  await p.submit(item(96000));const latest=item(144000);await p.submit(latest);latest.start_sample=999999;
  assert.equal(calls.length,1);assert.equal(p.pendingWindow.end,144000);
  release();await flight;await done;
  assert.deepEqual(calls,[96044,288044]);assert.equal(p.pendingWindow,null);
 });
 for(const mode of ['cancel','confirm'])await test(`latest-only ${mode} clears buffered window`,async()=>{
  let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r);let calls=0;
  global.fetch=async(url,o)=>{calls++;entered();await gate;return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,()=>{},false,true),flight=p.submit(item());await started;
  await p.submit(item(96000));if(mode==='cancel')p.cancel();else p.confirm(96000);
  assert.equal(p.pendingWindow,null);release();await flight;assert.equal(calls,1);
 });
 await test('latest-only expired buffered window is discarded',async()=>{
  const original=global.performance;let now=0;global.performance={now:()=>now};
  try {
   let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r);let calls=0;
   global.fetch=async(url,o)=>{calls++;entered();await gate;return Response.json(await result(url,o));};
   const p=new Preview('/api/v1/audio/preview',true,()=>{},false,true),flight=p.submit(item());await started;
   await p.submit(item(96000));now=3000;release();await flight;assert.equal(calls,1);assert.equal(p.pendingWindow,null);
  } finally {global.performance=original;}
 });
 await test('latest-only failure processes fresh audio without retrying failed input',async()=>{
  let release,entered,complete;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),done=new Promise(r=>complete=r),calls=[];
  global.fetch=async(url,o)=>{calls.push(o.body.size);if(calls.length===1){entered();await gate;return new Response('',{status:429});}return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>{if(s.status==='completed')complete();},false,true),flight=p.submit(item());await started;
  await p.submit(item(96000));release();await flight;await done;assert.deepEqual(calls,[96044,192044]);
 });
 await test('latest-only rejects invalid and older windows without replacing fresh pending audio',async()=>{
  let release,entered,complete;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),done=new Promise(r=>complete=r);
  global.fetch=async(url,o)=>{entered();await gate;return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>{if(s.status==='completed'&&s.value.sample_count===144000)complete();},false,true),flight=p.submit(item());await started;
  await p.submit(item(144000));await p.submit(item(96000));await p.submit(item(48000));
  await p.submit({...item(144000,48000),blob:new Blob(['invalid'])});assert.equal(p.pendingWindow.end,144000);
  release();await flight;await done;
 });
 await test('one-hour-equivalent producer burst keeps only one latest window',async()=>{
  let release,entered,complete;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),done=new Promise(r=>complete=r),calls=[];
  global.fetch=async(url,o)=>{const start=Number(new URL(url).searchParams.get('start_sample'));calls.push(start);
   if(calls.length===1){entered();await gate;}return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>{if(s.status==='completed'&&s.value.start_sample===1199*48000)complete();},false,true);
  const blob=item().blob,flight=p.submit({start_sample:0,sample_count:48000,blob});await started;
  for(let n=1;n<1200;n++)await p.submit({start_sample:n*48000,sample_count:48000,blob});
  assert.equal(p.pendingWindow.end,3600*16000);assert.equal(calls.length,1);
  release();await flight;await done;assert.deepEqual(calls,[0,1199*48000]);assert.equal(p.pendingWindow,null);
 });
 await test('latest-only incremental upload derives its base after active request completes',async()=>{
  let release,entered,complete;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r),done=new Promise(r=>complete=r),calls=[];
  const server=deltaServer(calls);let first=true;
  global.fetch=async(url,o)=>{if(first){first=false;entered();await gate;}return server(url,o);};
  const p=new Preview('/api/v1/audio/preview',true,s=>{if(s.status==='completed'&&s.value.sample_count===144000)complete();},true,true);
  const flight=p.submit(audioItem(48000));await started;await p.submit(audioItem(96000));await p.submit(audioItem(144000));
  release();await flight;await done;assert.deepEqual(calls.map(c=>c.size),[96044,192044]);
  assert.deepEqual(calls.map(c=>c.delta),[false,true]);
 });
 await test('confirmation during audio preparation suppresses obsolete upload',async()=>{
  let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r);let calls=0;
  class SlowBlob extends Blob {async arrayBuffer(){entered();await gate;return super.arrayBuffer();}}
  const audio=item();audio.blob=new SlowBlob([audio.blob]);
  global.fetch=async()=>{calls++;throw new Error('obsolete upload');};
  const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s));
  const flight=p.submit(audio);await started;p.confirm(48000);release();await flight;
  assert.equal(calls,0);assert.equal(states.at(-1).status,'confirmed');assert.equal(p.inFlight,false);
 });
 await test('confirmation aborts only covered work and drains newer pending audio',async()=>{
  let entered,complete;const started=new Promise(r=>entered=r),done=new Promise(r=>complete=r),calls=[],states=[];
  global.fetch=async(url,o)=>{calls.push(o);if(calls.length===1){entered();return new Promise((resolve,reject)=>o.signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true}));}return Response.json(await result(url,o));};
  const p=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='completed')complete();},false,true);
  const flight=p.submit(item());await started;await p.submit(item(96000));p.confirm(48000);
  assert.equal(calls[0].signal.aborted,true);await flight;await done;
  assert.equal(calls.length,2);assert.equal(states.filter(s=>s.status==='completed').length,1);
  assert.equal(states.at(-1).value.sample_count,96000);assert.equal(p.closed,false);
 });
 await test('partial confirmation does not abort an uncovered active window',async()=>{
  let release,entered;const gate=new Promise(r=>release=r),started=new Promise(r=>entered=r);let signal;
  global.fetch=async(url,o)=>{signal=o.signal;entered();await gate;return Response.json(await result(url,o));};
  const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s)),flight=p.submit(item());
  await started;p.confirm(24000);assert.equal(signal.aborted,false);release();await flight;
  assert.equal(states.at(-1).status,'completed');
 });
 await test('confirmation clears covered audio and hypothesis receipts before fresh upload',async()=>{
  const inputs=[audioItem(48000),audioItem(96000)],urls=[];let index=0;
  global.fetch=async(url,o)=>{urls.push(new URL(url));return Response.json(await aligned(url,o,inputs[index++],null,0));};
  const p=new Preview('/api/v1/audio/preview',true,()=>{},true,true);
  await p.submit(inputs[0]);assert.ok(p.uploadBaseline&&p.hypothesis);p.confirm(48000);
  assert.equal(p.uploadBaseline,null);assert.equal(p.hypothesis,null);await p.submit(inputs[1]);
  assert.equal(urls[1].searchParams.has('previous_source_sha256'),false);
  assert.equal(urls[1].searchParams.has('base_sha256'),false);
 });
 await test('confirmation during delta conflict suppresses obsolete full resend',async()=>{
  const calls=[],server=deltaServer(calls);let p;
  global.fetch=async(url,o)=>{if(!calls.length)return server(url,o);calls.push({});p.confirm(96000);return new Response('',{status:409});};
  const states=[];p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true,true);
  await p.submit(audioItem(48000));await p.submit(audioItem(96000));
  assert.equal(calls.length,2);assert.equal(states.at(-1).status,'confirmed');
 });
 await test('reject unknown preview decoding policy',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.decoding_policy='unknown';return Response.json(r);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('reject decoding policy changes between staged frames',async()=>{
  const states=[];global.fetch=async(url,o)=>{const parts=frames(await result(url,o));
   parts[0].value.decoding_policy='native_fallback';parts[1].value.decoding_policy='temperature_zero';return streaming(parts);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 for(const beam of [null,4,'3',false])await test('reject malformed preview beam '+beam,async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.beam_size=beam;return Response.json(r);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('reject different beam widths in staged results',async()=>{
  const states=[];global.fetch=async(url,o)=>{const parts=frames(await result(url,o));
   parts[0].value.beam_size=3;parts[1].value.beam_size=5;return streaming(parts);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('accept balanced beam3 staged results',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.beam_size=3;return streaming(frames(r));};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.beam_size,3);
 });
 for(const threads of [null,3,'4'])await test('reject malformed preview threads '+threads,async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.cpu_threads=threads;return Response.json(r);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('reject changed threads across staged frames',async()=>{
  const states=[];global.fetch=async(url,o)=>{const parts=frames(await result(url,o));
   parts[0].value.cpu_threads=2;parts[1].value.cpu_threads=4;return streaming(parts);};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'unavailable');
 });
 await test('accept explicit four-thread preview result',async()=>{
  const states=[];global.fetch=async(url,o)=>{const r=await result(url,o);r.cpu_threads=4;return streaming(frames(r));};
  await new Preview('/api/v1/audio/preview',true,s=>states.push(s)).submit(item());
  assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.cpu_threads,4);
 });
 console.log(`passed ${passed}`);
})().catch(e=>{console.error(e);process.exit(1);});

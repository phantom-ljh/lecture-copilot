"use strict";
// Controlled clock and synthetic responses exercise the actual browser client.
const assert = require('node:assert/strict'), fs = require('node:fs');
const {createHash} = require('node:crypto');
global.window = {}; global.location = {href:'https://classroom.example/', origin:'https://classroom.example'};
if (!global.crypto) global.crypto = require('node:crypto').webcrypto;
new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8'))();
const Preview = window.LectureClassroomPreviewClient;
const real = {setTimeout, clearTimeout, performance, fetch, crypto};
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
// Keep real SHA-256 values but remove worker-pool scheduling from the fake clock.
const fixtureCrypto = {randomUUID:require('node:crypto').randomUUID,
  subtle:{digest:async(algorithm,bytes)=>{
    assert.equal(algorithm,'SHA-256');return Uint8Array.from(createHash('sha256').update(Buffer.from(bytes)).digest()).buffer;
  }}};
const flush = async () => { for (let i=0;i<12;i++) await new Promise(setImmediate); };
class Clock {
  constructor() { this.now=0; this.timers=new Map(); this.id=0; }
  set(fn, ms) { const id=++this.id; this.timers.set(id,{fn,at:this.now+ms}); return id; }
  clear(id) { this.timers.delete(id); }
  async advance(to) {
    assert.ok(to>=this.now);
    for (;;) {
      const first=[...this.timers.entries()].filter(([,t])=>t.at<=to).sort((a,b)=>a[1].at-b[1].at||a[0]-b[0])[0];
      if (!first) break;
      this.now=first[1].at; this.timers.delete(first[0]); first[1].fn(); await flush();
    }
    this.now=to; await flush();
  }
  install() {
    Object.defineProperty(global,'crypto',{value:fixtureCrypto,writable:true,configurable:true});
    global.performance={now:()=>this.now}; global.setTimeout=(fn,ms)=>this.set(fn,ms);
    global.clearTimeout=id=>this.clear(id);
  }
}
function item(count=48000,start=0) {
  class FixtureBlob extends Blob {
    constructor(bytes){super([bytes]);this.bytes=bytes;}
    async arrayBuffer(){return this.bytes.slice().buffer;}
  }
  return {start_sample:start,sample_count:count,blob:new FixtureBlob(new Uint8Array(44+count*2))};
}
async function result(url,o,full=o.body) {
  const bytes=Buffer.from(await full.arrayBuffer()), text='Synthetic scheduling fixture';
  return {scope:'provisional-caption-v1',stable:false,start_sample:Number(new URL(url).searchParams.get('start_sample')),
    sample_count:(bytes.length-44)/2,transcription:{source:{filename:'preview.wav',size_bytes:bytes.length,sha256:hash(bytes)},
      duration_seconds:(bytes.length-44)/32000,language:'en',raw_text:text,
      segments:[{start_seconds:0,end_seconds:1,text}],corrected_text:null},
    translation_status:'completed',translation:{source_text:text,source_sha256:hash(text),
      translated_text:'测试',chunks:[{source_text:text,translated_text:'测试'}]}};
}
const busy = (hint='1') => new Response('',{status:429,headers:hint==null?{}:{'Retry-After':hint}});
let passed=0;
async function test(name,fn) {
  const clock=new Clock(); clock.install();
  try { await fn(clock); assert.equal(clock.timers.size,0,'timer leaked'); passed++; console.log(name); }
  finally { Object.assign(global,real); }
}
async function tests() {
  await test('hinted busy response retries identical request once capacity returns',async clock=>{
    const calls=[],states=[]; global.fetch=async(u,o)=>{calls.push({u:String(u),o});return calls.length===1?busy():Response.json(await result(u,o));};
    const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),false,true,true);
    const flight=p.submit(item()); await flush(); assert.equal(calls.length,1);
    await clock.advance(999); assert.equal(calls.length,1); await clock.advance(1000); await flight;
    assert.equal(calls.length,2); assert.equal(states.at(-1).status,'completed');
    assert.equal(calls[0].u,calls[1].u); assert.equal(calls[0].o.body,calls[1].o.body);
    assert.equal(calls[1].o.credentials,'same-origin'); assert.equal(calls[1].o.redirect,'error');
  });
  await test('sustained busy load stops after one retry and cancels every response body',async clock=>{
    let calls=0,cancels=0; global.fetch=async()=>{calls++;return new Response(new ReadableStream({cancel(){cancels++;}}),{status:429,headers:{'Retry-After':'1'}});};
    const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),false,true,true);
    const flight=p.submit(item()); await flush(); await clock.advance(2000); await flight;
    assert.equal(calls,2); assert.equal(cancels,2); assert.equal(states.at(-1).status,'unavailable');
    await clock.advance(60000); assert.equal(calls,2);
  });
  await test('newest pending window interrupts busy wait immediately',async clock=>{
    let complete;const done=new Promise(r=>complete=r),counts=[],states=[];
    global.fetch=async(u,o)=>{counts.push((o.body.size-44)/2);return counts.length===1?busy():Response.json(await result(u,o));};
    const p=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='completed')complete();},false,true,true);
    const flight=p.submit(item()); await flush(); await clock.advance(500);
    await p.submit(item(96000)); await flight; await done; await flush();
    assert.deepEqual(counts,[48000,96000]); assert.equal(clock.now,500);
    assert.equal(states.at(-1).value.sample_count,96000);
  });
  for (const mode of ['cancel','confirm']) await test(mode+' aborts busy wait without retry or late UI update',async clock=>{
    let calls=0; const states=[]; global.fetch=async()=>{calls++;return busy();};
    const p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),false,true,true),flight=p.submit(item());
    await flush(); await clock.advance(500); mode==='cancel'?p.cancel():p.confirm(48000);
    await flight; await clock.advance(4000); assert.equal(calls,1);
    assert.equal(states.at(-1).status,mode==='cancel'?'stopped':'confirmed');
  });
  for (const hint of [null,'0','2','999999','Wed, 21 Oct 2026 07:28:00 GMT'])
    await test('unrecognized retry hint is not retried: '+hint,async()=>{
      let calls=0; global.fetch=async()=>{calls++;return busy(hint);};
      const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),false,true,true);
      await p.submit(item()); assert.equal(calls,1); assert.equal(states.at(-1).status,'unavailable');
    });
  await test('legacy no-queue mode does not enable retries',async()=>{
    let calls=0; global.fetch=async()=>{calls++;return busy();};
    await new Preview('/api/v1/audio/preview',true,()=>{}).submit(item()); assert.equal(calls,1);
  });
  await test('latest-only default leaves recovery disabled',async()=>{
    let calls=0; global.fetch=async()=>{calls++;return busy();};
    await new Preview('/api/v1/audio/preview',true,()=>{},false,true).submit(item()); assert.equal(calls,1);
  });
  for(const status of [500,503,504]) await test('model or transport status is never retried: '+status,async()=>{
    let calls=0; global.fetch=async()=>{calls++;return new Response('',{status,headers:{'Retry-After':'1'}});};
    await new Preview('/api/v1/audio/preview',true,()=>{},false,true,true).submit(item()); assert.equal(calls,1);
  });
  await test('network exception is not retried',async()=>{
    let calls=0; global.fetch=async()=>{calls++;throw new TypeError('offline');};
    await new Preview('/api/v1/audio/preview',true,()=>{},false,true,true).submit(item()); assert.equal(calls,1);
  });
  await test('slow first busy response exhausts freshness budget',async clock=>{
    let release,calls=0; global.fetch=async()=>{calls++;return new Promise(r=>release=r);};
    const p=new Preview('/api/v1/audio/preview',true,()=>{},false,true,true),flight=p.submit(item());
    await flush(); await clock.advance(2000); release(busy()); await flight; assert.equal(calls,1);
  });
  await test('window arriving during response cancellation is not held by an old retry timer',async()=>{
    let p,calls=0,complete;const done=new Promise(r=>complete=r); global.fetch=async(u,o)=>{
      if(++calls===1)return new Response(new ReadableStream({cancel(){void p.submit(item(96000));}}),{status:429,headers:{'Retry-After':'1'}});
      return Response.json(await result(u,o));
    };
    const states=[];p=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='completed')complete();},false,true,true);
    await p.submit(item()); await done; await flush(); assert.equal(calls,2); assert.equal(states.at(-1).value.sample_count,96000);
  });
  await test('busy delta conflict retains exact full-window fallback binding',async clock=>{
    const full=item(96000),calls=[];global.fetch=async(u,o)=>{
      calls.push({u:new URL(u),size:o.body.size});
      if(calls.length===2)return busy(); if(calls.length===3)return new Response('',{status:409});
      return Response.json(await result(u,o,calls.length===1?o.body:full.blob));
    };
    const states=[],p=new Preview('/api/v1/audio/preview',true,s=>states.push(s),true,true,true);
    await p.submit(item()); const flight=p.submit(full); await flush(); await clock.advance(1000); await flight;
    assert.equal(calls.length,4); assert.equal(calls[1].size,calls[2].size);
    assert.equal(calls[1].u.searchParams.has('base_sha256'),true);
    assert.equal(calls[3].u.searchParams.has('base_sha256'),false);
    assert.equal(calls[3].size,full.blob.size); assert.equal(states.at(-1).status,'completed');
  });
  console.log(`passed ${passed}`);
}
module.exports={Clock,flush,item,result,Preview,real,busy};
if(require.main===module)tests().catch(e=>{console.error(e);process.exitCode=1;});

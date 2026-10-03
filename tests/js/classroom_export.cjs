'use strict';
const assert = require('node:assert/strict');
const {exportFile} = require('../../src/lecture_copilot/web/classroom-transcript-client.js');
const record = {capture_id:'fixture', state:'interrupted', chunk_count:0, chunks:[]};
const config = {captures_url:'/api/v1/captures'};
const payload = () => ({schema_version:'1', kind:'classroom_raw_transcripts', time_basis:'sample_offset_seconds', sample_rate:16000,
  capture:record, requested_language:'en', transcripts:[], missing_sequences:[], completed_count:0, complete:true});
const signal = () => new AbortController().signal;
(async () => {
  global.fetch = async (url, options) => {
    assert.match(url, /language=en&format=json$/); assert.equal(options.cache,'no-store');
    return Response.json(payload());
  };
  assert.deepEqual(JSON.parse(await (await exportFile(config,record,'en','json',signal())).text()), payload());
  for (const mutate of [x=>{x.capture={...record,capture_id:'wrong'};}, x=>{x.missing_sequences=[0];},
    x=>{x.complete=false;}, x=>{x.requested_language='zh';}, x=>{x.transcripts=[null];}]) {
    const value=payload(); mutate(value); global.fetch=async()=>Response.json(value);
    await assert.rejects(exportFile(config,record,'en','json',signal()));
  }
  for (const headers of [{'Content-Type':'text/html'}, {'Content-Type':'application/json','Content-Length':'33554433'},
    {'Content-Type':'application/json','Content-Length':'1'}]) {
    global.fetch=async()=>new Response(JSON.stringify(payload()),{headers});
    await assert.rejects(exportFile(config,record,'en','json',signal()));
  }
  let cancelled=false;
  global.fetch=async()=>new Response(new ReadableStream({start(controller){controller.enqueue(new Uint8Array(32*1024*1024+1));},
    cancel(){cancelled=true;}}),{headers:{'Content-Type':'text/plain'}});
  await assert.rejects(exportFile(config,record,'en','txt',signal()), /超过/); assert.equal(cancelled,true);
  const owner=new AbortController();
  global.fetch=async()=>{owner.abort();return Response.json(payload());};
  await assert.rejects(exportFile(config,record,'en','json',owner.signal), {name:'AbortError'});
  global.fetch=async()=>new Response('原文',{headers:{'Content-Type':'text/plain; charset=utf-8'}});
  assert.equal(await (await exportFile(config,record,'en','txt',signal())).text(),'原文');
  console.log('classroom export contract checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

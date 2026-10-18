"use strict";
// Real HTTP + production client, synthetic ASR/MT responses; no model inference.
const http=require('node:http'),assert=require('node:assert/strict'),fs=require('node:fs');
const {createHash}=require('node:crypto');
global.window={};global.crypto??=require('node:crypto').webcrypto;
new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8'))();
const Preview=window.LectureClassroomPreviewClient,hash=b=>createHash('sha256').update(b).digest('hex');
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function item(count=48000){
 const b=Buffer.alloc(44+2*count);b.write('RIFF');b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);
 b.writeUInt32LE(16,16);b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);
 b.writeUInt32LE(32000,28);b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);b.write('data',36);b.writeUInt32LE(2*count,40);
 return {start_sample:0,sample_count:count,blob:new Blob([b],{type:'audio/wav'})};
}
function value(bytes){
 const text='Synthetic TCP fixture';return {scope:'provisional-caption-v1',stable:false,start_sample:0,
 sample_count:(bytes.length-44)/2,transcription:{source:{filename:'preview.wav',size_bytes:bytes.length,sha256:hash(bytes)},
 duration_seconds:(bytes.length-44)/32000,language:'en',raw_text:text,segments:[{start_seconds:0,end_seconds:1,text}],corrected_text:null},
 translation_status:'completed',translation:{source_text:text,source_sha256:hash(text),translated_text:'测试',chunks:[{source_text:text,translated_text:'测试'}]}};
}
async function scenario(mode){
 let seen;const first=new Promise(r=>seen=r),requests=[],states=[];
 const server=http.createServer(async(req,res)=>{
  const parts=[];for await(const block of req)parts.push(block);
  const bytes=Buffer.concat(parts);requests.push({at:performance.now(),sha256:hash(bytes),size:bytes.length});
  if(requests.length===1||mode==='sustained'){
   res.writeHead(429,{'Retry-After':'1','Content-Type':'application/json'});res.end('{}');seen();
  }else{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(value(bytes)));}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const origin=`http://127.0.0.1:${server.address().port}`;global.location={href:origin+'/',origin};
 let complete;const completed=new Promise(r=>complete=r);
 const client=new Preview('/api/v1/audio/preview',true,s=>{states.push(s);if(s.status==='completed')complete();},false,true,true);
 try{
  const flight=client.submit(item());await first;
  if(mode==='cancel'){await sleep(100);client.cancel();}
  if(mode==='newest'){await sleep(100);await client.submit(item(96000));}
  await flight;
  if(mode==='newest')await completed;
  if(mode==='cancel')await sleep(1100);
  assert.equal(requests.length,mode==='cancel'?1:2);
  if(mode==='recover'){
   assert.equal(states.at(-1).status,'completed');assert.equal(requests[0].sha256,requests[1].sha256);
   assert.ok(requests[1].at-requests[0].at>=950);
  }else if(mode==='sustained')assert.equal(states.at(-1).status,'unavailable');
  else if(mode==='cancel')assert.equal(states.at(-1).status,'stopped');
  else{assert.equal(states.at(-1).value.sample_count,96000);assert.ok(requests[1].at-requests[0].at<950);}
  return {mode,status:'passed',http_requests:requests.length,
   inter_request_seconds:requests.length>1?(requests[1].at-requests[0].at)/1000:null};
 }finally{client.cancel();server.closeAllConnections();await new Promise(r=>server.close(r));}
}
(async()=>{
 const trials=[];for(const mode of ['recover','sustained','cancel','newest'])trials.push(await scenario(mode));
 console.log(JSON.stringify({scope:'actual_loopback_http_synthetic_inference',native_inference_measured:false,
  actual_browser_measured:false,passed_scenarios:trials.length,trials}));
})().catch(e=>{console.error(e);process.exitCode=1;});

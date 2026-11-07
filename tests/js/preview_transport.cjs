'use strict';
const fs=require('node:fs'),assert=require('node:assert/strict');
const origin=process.argv[2];global.window={};global.location={href:origin+'/',origin};
global.crypto ??= require('node:crypto').webcrypto;
new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8'))();
const Preview=window.LectureClassroomPreviewClient;
const source=fs.readFileSync(process.argv[3]);
function item(count) {
 const bytes=Buffer.from(source.subarray(0,44+count*2));bytes.writeUInt32LE(36+count*2,4);bytes.writeUInt32LE(count*2,40);
 return {start_sample:0,sample_count:count,blob:new Blob([bytes],{type:'audio/wav'})};
}
async function trial(latestOnly) {
 await fetch(origin+'/test-preview-reset-cache',{method:'POST'});
 const started=performance.now(),states=[];let began,finished;
 const first=new Promise(r=>began=r),done=new Promise(r=>finished=r);
 const client=new Preview('/api/v1/audio/preview',true,state=>{
  states.push({status:state.status,count:state.value?.sample_count,seconds:(performance.now()-started)/1000});
  if(state.status==='translating')began();
  if(state.status==='completed'&&state.value.sample_count===(latestOnly?144000:48000))finished();
 },true,latestOnly);
 const flight=client.submit(item(48000));await first;
 await client.submit(item(96000));await client.submit(item(144000));
 await flight;await done;
 assert.equal(states.filter(s=>s.status==='completed').length,latestOnly?2:1);
 assert.equal(client.pendingWindow,null);client.cancel();
 return {latest_only:latestOnly,completed_windows:states.filter(s=>s.status==='completed').length,
  english_frames:states.filter(s=>s.status==='translating').length,
  first_english_seconds:states.find(s=>s.status==='translating').seconds,
  total_seconds:states.findLast(s=>s.status==='completed').seconds};
}
const timer=setTimeout(()=>{console.error('TCP validation budget exceeded');process.exit(1);},15000);
async function cancelTrial() {
 await fetch(origin+'/test-preview-reset-cache',{method:'POST'});
 let began;const first=new Promise(r=>began=r),states=[];
 const client=new Preview('/api/v1/audio/preview',true,s=>{states.push(s.status);if(s.status==='translating')began();},true,true);
 const flight=client.submit(item(48000));await first;await client.submit(item(96000));client.cancel();await flight;
 assert.equal(client.pendingWindow,null);assert.equal(states.at(-1),'stopped');assert.equal(states.includes('completed'),false);
 const deadline=performance.now()+1500;
 while(true) {
  const audit=await (await fetch(origin+'/test-preview-audit')).json();
  if(!audit.preview_busy)break;
  if(performance.now()>=deadline)throw new Error('cancelled worker did not release admission');
  await new Promise(r=>setTimeout(r,20));
 }
 return {pending_cleared:true,late_completion_suppressed:true,admission_released:true};
}
(async()=>{
 const trials=[await trial(false),await trial(true)];
 const cancellation=await cancelTrial();
 const audit=await (await fetch(origin+'/test-preview-audit')).json();
 assert.equal(audit.asr_calls,4);
 // Identical synthetic text uses the existing translation cache; no throughput claim.
 assert.ok(audit.translation_calls>=1);
 console.log(JSON.stringify({scope:'production_client_loopback_tcp_with_synthetic_inference',trials,audit,cancellation,
  native_model_executed:false,browser_executed:false,accuracy_improvement_verified:false}));
 clearTimeout(timer);
})().catch(e=>{console.error(e);clearTimeout(timer);process.exit(1);});

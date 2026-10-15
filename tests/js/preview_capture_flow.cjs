'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs');
global.crypto ??= require('node:crypto').webcrypto;
global.window={};global.location={href:'https://classroom.example/',origin:'https://classroom.example'};
let Processor,node;
class Base {constructor(){this.port={postMessage:message=>queueMicrotask(()=>node.port.onmessage({data:message}))};}}
new Function('AudioWorkletProcessor','sampleRate','registerProcessor',fs.readFileSync('src/lecture_copilot/web/classroom-worklet.js','utf8'))(Base,16000,(_,Type)=>Processor=Type);
class AudioNode {
 constructor(context,name,options){node=this;this.processor=new Processor(options);this.port={postMessage:data=>queueMicrotask(()=>this.processor.port.onmessage({data}))};}
 addEventListener(){} removeEventListener(){} connect(){} disconnect(){}
}
global.AudioWorkletNode=AudioNode;
window.AudioContext=class {
 constructor(){this.sampleRate=16000;this.state='running';this.audioWorklet={addModule:async()=>{}};}
 createMediaStreamSource(){return {connect(){},disconnect(){}};}
 async resume(){} async close(){}
};
Object.defineProperty(global,'navigator',{value:{mediaDevices:{getUserMedia:async()=>({getAudioTracks:()=>[{readyState:'live'}],getTracks:()=>[{stop(){}}]})}},configurable:true});
for(const name of ['classroom-capture','classroom-preview-client'])new Function(fs.readFileSync(`src/lecture_copilot/web/${name}.js`,'utf8'))();
async function sha(bytes){return Buffer.from(await crypto.subtle.digest('SHA-256',bytes)).toString('hex');}
async function response(url,o){
 const u=new URL(url),count=(o.body.size-44)/2,text='Revenue increased.';
 return Response.json({scope:'provisional-caption-v1',stable:false,start_sample:Number(u.searchParams.get('start_sample')),sample_count:count,
  transcription:{source:{filename:'preview.wav',size_bytes:o.body.size,sha256:await sha(await o.body.arrayBuffer())},duration_seconds:count/16000,language:'en',raw_text:text,segments:[{text,start_seconds:0,end_seconds:1}]},
  translation_status:'completed',translation:{source_text:text,source_sha256:await sha(new TextEncoder().encode(text)),
   translated_text:'收入增加。',chunks:[{source_text:text,translated_text:'收入增加。'}]}});
}
async function flush(){for(let i=0;i<12;i++)await Promise.resolve();}
const timer=setTimeout(()=>{console.error('capture flow timed out');process.exit(1);},10000);
(async()=>{
 let entered,release,complete;const started=new Promise(r=>entered=r),gate=new Promise(r=>release=r),done=new Promise(r=>complete=r),calls=[];
 global.fetch=async(url,o)=>{
  calls.push(Number(new URL(url).searchParams.get('start_sample')));
  const result=await response(url,o);if(calls.length!==1)return result;
  const final=await result.json(),initial=structuredClone(final),encoder=new TextEncoder();
  initial.translation_status='not_requested';initial.translation=null;
  return new Response(new ReadableStream({start(controller){
   controller.enqueue(encoder.encode(JSON.stringify({event:'transcript',value:initial})+'\n'));entered();
   void gate.then(()=>{controller.enqueue(encoder.encode(JSON.stringify({event:'completed',value:final})+'\n'));controller.close();});
  }}),{headers:{'Content-Type':'application/x-ndjson'}});
 };
 const client=new window.LectureClassroomPreviewClient('/api/v1/audio/preview',true,s=>{if(s.status==='completed'&&s.value.start_sample===48000)complete();},false,true);
 const capture=new window.LectureClassroomCapture('/api/v1/captures','fixture',()=>{},async owner=>{owner.preview=client;return owner.saved;},15);
 capture.json=async()=>({capture_id:capture.id,title:'fixture',state:'open',chunks:[],chunk_count:0,sample_rate:16000,total_samples:0});
 await capture.start();assert.equal(capture.phase,'recording');
 node.processor.process([[new Float32Array(48000)]]);await started;await flush();
 // Feed nine more seconds while the original network request remains blocked.
 for(let n=0;n<3;n++){node.processor.process([[new Float32Array(48000)]]);await flush();}
 assert.equal(calls.length,1);assert.equal(client.pendingWindow.end,192000);
 assert.equal(client.pendingWindow.item.sample_count,144000);
 assert.equal(capture.queue.length,0);assert.equal(node.processor.previewCredits,1);
 release();await done;assert.deepEqual(calls,[0,48000]);
 client.cancel();capture.abandon();clearTimeout(timer);
 console.log('capture/worklet/client flow passed; one active and one newest pending');
})().catch(error=>{console.error(error);clearTimeout(timer);process.exit(1);});

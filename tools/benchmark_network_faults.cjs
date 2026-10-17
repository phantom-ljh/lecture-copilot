'use strict';
// Real loopback HTTP/socket faults with production JS clients and synthetic speech.
const http=require('node:http'), assert=require('node:assert/strict'), fs=require('node:fs');
const {createHash,webcrypto}=require('node:crypto');global.crypto??=webcrypto;
const live=require('../src/lecture_copilot/web/classroom-live-client.js');
const sha=value=>createHash('sha256').update(value).digest('hex');
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const id='3eebc413-c5e8-4f84-8c47-2d46ac8a71e3', hash='a'.repeat(64);
const record={capture_id:id,sample_rate:16000,state:'completed',chunk_count:1,total_samples:480000,
  live_plan:{policy:'committed-live-v1',language:'en',decoding_hints_sha256:null,translate_chinese:false,summarize_chinese:false},decoding_hints:null,
  chunks:[{sequence:0,start_sample:0,sample_count:480000,size_bytes:960044,sha256:hash}]};
const receipt={capture_id:id,sequence:0,requested_language:'en',result_sha256:hash,start_sample:0,sample_count:480000,
  result:{source:{sha256:hash,size_bytes:960044,filename:`classroom-${id}-000.wav`},engine:'synthetic',model_name:'fixture',language:'en',course:null,corrected_text:null,sample_rate:16000,channels:1,duration_seconds:30,inference_seconds:0,raw_text:'original',segments:[{start_seconds:0,end_seconds:1,text:'original'}]}};
async function fragmented(response, text) {
  const bytes=Buffer.from(text), third=Math.ceil(bytes.length/3);
  for(let i=0;i<bytes.length;i+=third){await sleep(i?40:20);if(response.destroyed)return;response.write(bytes.subarray(i,i+third));}
  response.end();
}
async function until(check){const end=performance.now()+5000;while(!check()){if(performance.now()>end)throw Error('recovery deadline');await sleep(5);}}
async function main(){
  const output=process.argv[2];if(!output||fs.existsSync(output))throw Error('new output path required');
  let saved=false,posts=0,progressReads=0,previewRequests=0,serverFailure=null;
  const server=http.createServer((request,response)=>{void(async()=>{
    const url=new URL(request.url,'http://localhost');
    const chunks=[];for await(const block of request)chunks.push(block);const content=Buffer.concat(chunks);
    if(url.pathname.endsWith('/transcripts')){
      progressReads++;response.writeHead(200,{'Content-Type':'application/json'});
      return fragmented(response,JSON.stringify({capture_id:id,language:'en',chunk_count:1,completed:saved?[{sequence:0,source_sha256:hash,result_sha256:hash}]:[]}));
    }
    if(url.pathname.endsWith('/transcript')){
      if(request.method==='POST'){posts++;saved=true;request.socket.destroy();return;}
      response.writeHead(200,{'Content-Type':'application/json'});return fragmented(response,JSON.stringify(receipt));
    }
    if(url.pathname.endsWith('/preview')){
      previewRequests++;const count=(content.length-44)/2,text='source-bound English';
      const initial={scope:'provisional-caption-v1',stable:false,start_sample:Number(url.searchParams.get('start_sample')),sample_count:count,
        transcription:{source:{filename:'preview.wav',size_bytes:content.length,sha256:sha(content)},duration_seconds:count/16000,language:'en',raw_text:text,segments:[{start_seconds:0,end_seconds:1,text}],corrected_text:null},translation_status:'not_requested',translation:null};
      response.writeHead(200,{'Content-Type':'application/x-ndjson'});
      response.write(JSON.stringify({event:'transcript',value:initial})+'\n');
      if(previewRequests===1){await sleep(120);request.socket.destroy();return;}
      if(previewRequests===3)return; // Headers and English arrive, then the connection stalls.
      const final=structuredClone(initial);final.translation_status='completed';
      final.translation={source_text:text,source_sha256:sha(text),translated_text:'中文',chunks:[{source_text:text,translated_text:'中文'}]};
      return fragmented(response,JSON.stringify({event:'completed',value:final})+'\n');
    }
    response.writeHead(404);response.end();
  })().catch(error=>{serverFailure=error;response.destroy();});});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin=`http://127.0.0.1:${server.address().port}`;
  const report={scope:'real_loopback_http_faults_with_synthetic_speech',real_tcp:true,
    native_model_executed:false,internet_network_measured:false,actual_browser_measured:false,
    accuracy_improvement_verified:false,commercial_acceptance_verified:false,
    fixtures:'Synthetic source-bound receipts; no MIT inference or speech accuracy measurement.',items:[]};
  try{
    const p=new live.Pipeline({captures_url:origin+'/api/v1/captures',asr_timeout_seconds:180,summary_timeout_seconds:60},record,()=>{});
    const started=performance.now();await p.pump();assert.equal(p.networkFailure,true);
    const failedAt=performance.now();await until(()=>!p.failed&&!p.running&&p.transcripts===1);
    assert.equal(posts,1);assert.equal(p.recoveries,1);assert.ok(progressReads>=2);
    report.items.push({fault:'saved_formal_POST_acknowledgement_socket_reset',
      failure_to_recovered_seconds:(performance.now()-failedAt)/1000,total_seconds:(performance.now()-started)/1000,
      automatic_recoveries:p.recoveries,formal_posts:posts,progress_reads:progressReads,source_validation_passed:true});p.cancel();
    global.window={};global.location={href:origin+'/',origin};
    new Function(fs.readFileSync('src/lecture_copilot/web/classroom-preview-client.js','utf8'))();
    const states=[],preview=new window.LectureClassroomPreviewClient('/api/v1/audio/preview',true,s=>states.push(s));
    const item=(count,start=0)=>({start_sample:start,sample_count:count,blob:new Blob([new Uint8Array(44+count*2)])});
    const start=performance.now();await preview.submit(item(48000));
    assert.equal(states.at(-1).status,'partial');assert.equal(states.at(-1).value.translation,null);
    assert.equal(states.at(-1).value.transcription.raw_text,'source-bound English');
    const recoveredAt=performance.now();await preview.submit(item(96000));
    assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.translation.translated_text,'中文');
    report.items.push({fault:'preview_socket_reset_after_valid_English',english_retained:true,
      interrupted_request_seconds:(recoveredAt-start)/1000,next_window_completed_seconds:(performance.now()-recoveredAt)/1000,
      preview_requests:previewRequests,source_validation_passed:true});
    const stalledAt=performance.now();await preview.submit(item(144000));const stalledSeconds=(performance.now()-stalledAt)/1000;
    assert.equal(states.at(-1).status,'partial');assert.ok(stalledSeconds>=4.9&&stalledSeconds<15);
    assert.equal(preview.inFlight,false);await preview.submit(item(144000,48000));
    assert.equal(states.at(-1).status,'completed');assert.equal(states.at(-1).value.start_sample,48000);
    report.items.push({fault:'preview_connection_stalls_after_valid_English',english_retained:true,
      stalled_request_seconds:stalledSeconds,next_window_completed:true,source_validation_passed:true});preview.cancel();
    assert.equal(serverFailure,null);
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
  fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify(report));
}
main().catch(error=>{console.error(error);process.exitCode=1;});

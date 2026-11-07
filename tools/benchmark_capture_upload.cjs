'use strict';
// Actual FastAPI/SQLite audio storage, real TCP fault proxy, production capture client.
const assert=require('node:assert/strict'),http=require('node:http'),fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {spawn,execFileSync}=require('node:child_process'),{webcrypto,createHash}=require('node:crypto');global.crypto??=webcrypto;
const sha=bytes=>createHash('sha256').update(bytes).digest('hex'),sleep=ms=>new Promise(r=>setTimeout(r,ms));
function wav(seed){const samples=15*16000,bytes=Buffer.alloc(44+samples*2);
  bytes.write('RIFF',0);bytes.writeUInt32LE(bytes.length-8,4);bytes.write('WAVEfmt ',8);bytes.writeUInt32LE(16,16);
  bytes.writeUInt16LE(1,20);bytes.writeUInt16LE(1,22);bytes.writeUInt32LE(16000,24);bytes.writeUInt32LE(32000,28);
  bytes.writeUInt16LE(2,32);bytes.writeUInt16LE(16,34);bytes.write('data',36);bytes.writeUInt32LE(samples*2,40);
  for(let i=0;i<samples;i++)bytes.writeInt16LE((i*seed)%20001-10000,44+i*2);return bytes;
}
async function listen(server){await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));return server.address().port;}
async function main(){
  const output=process.argv[2],baseline=process.argv[3];
  if(!output||fs.existsSync(output)||(baseline&&!/^[0-9a-f]{7,40}$/.test(baseline)))throw Error('new output and optional commit SHA required');
  const clientSource=baseline?execFileSync('git',['show',baseline+':src/lecture_copilot/web/classroom-capture.js'],{encoding:'utf8'}):fs.readFileSync('src/lecture_copilot/web/classroom-capture.js','utf8');
  global.window={};new Function(clientSource)();
  const probe=http.createServer();const port=await listen(probe);await new Promise(r=>probe.close(r));
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'capture-upload-'));
  const env={...process.env,PYTHONPATH:path.resolve('src'),LECTURE_COPILOT_SESSION_DATABASE_PATH:path.join(directory,'sessions.sqlite3'),LECTURE_COPILOT_COURSE_DATABASE_PATH:path.join(directory,'courses.sqlite3'),LECTURE_COPILOT_ENABLE_LIVE_PREVIEW:'false'};
  delete env.LECTURE_COPILOT_NETWORK_ORIGIN;delete env.LECTURE_COPILOT_NETWORK_ACCESS_TOKEN;
  const python=process.env.LECTURE_COPILOT_BENCHMARK_PYTHON||'.venv/bin/python';
  const backend=spawn(python,['-m','uvicorn','lecture_copilot.main:app','--host','127.0.0.1','--port',String(port),'--log-level','warning'],{env,stdio:'ignore'});
  const upstream=`http://127.0.0.1:${port}`;let mode='',faulted=false,puts=[],gets=0,proxyFailure=null,activeCapture=null;
  const proxy=http.createServer((request,response)=>{void(async()=>{
    const blocks=[];for await(const b of request)blocks.push(b);const body=Buffer.concat(blocks);
    const target=request.url.match(/\/chunks\/(\d+)$/),sequence=target?Number(target[1]):null;
    if(request.method==='PUT'){
      puts.push(sequence);
      if(sequence===1&&!faulted&&mode==='http503'){faulted=true;response.writeHead(503);response.end();return;}
      if(sequence===1&&!faulted&&['before_save','persistent'].includes(mode)){faulted=true;request.socket.destroy();return;}
    }
    if(request.method==='GET'&&!request.url.includes('/chunks/')){
      gets++;if(mode==='persistent'&&faulted){request.socket.destroy();return;}
      if(mode==='abandoned'&&faulted)activeCapture.abandon();
    }
    const result=await fetch(upstream+request.url,{method:request.method,
      headers:request.headers['content-type']?{'Content-Type':request.headers['content-type']}:{},
      ...(request.method==='GET'?{}:{body})});
    const bytes=Buffer.from(await result.arrayBuffer());
    if(request.method==='GET'&&mode==='wrong_current'&&faulted){
      const value=JSON.parse(bytes);value.chunks[1].sha256='c'.repeat(64);
      response.writeHead(result.status,{'Content-Type':'application/json'});response.end(JSON.stringify(value));return;
    }
    if(request.method==='PUT'&&sequence===1&&!faulted){faulted=true;
      if(['after_save','wrong_current','abandoned'].includes(mode)){request.socket.destroy();return;}
      if(mode==='bad_json'){response.writeHead(200,{'Content-Type':'application/json'});response.end('{');return;}
      if(mode==='changed_prefix'){const value=JSON.parse(bytes);value.chunks[0].sha256='b'.repeat(64);
        response.writeHead(result.status,{'Content-Type':'application/json'});response.end(JSON.stringify(value));return;}
    }
    response.writeHead(result.status,{'Content-Type':result.headers.get('content-type')??'application/json'});response.end(bytes);
  })().catch(error=>{proxyFailure=error;response.destroy();});});
  const report={scope:'real_fastapi_capture_upload_faults',actual_backend:true,real_tcp:true,actual_microphone:false,
    native_model_executed:false,internet_network_measured:false,accuracy_improvement_verified:false,
    client_source:baseline??'working_tree',audio:'three distinct synthetic canonical 15-second PCM WAV chunks',items:[]};
  try{
    const deadline=performance.now()+10000;
    while(true){if(backend.exitCode!==null||performance.now()>deadline)throw Error('backend startup failed');
      try{if((await fetch(upstream+'/api/v1/health')).ok)break;}catch{}await sleep(100);
    }
    const proxyPort=await listen(proxy),base=`http://127.0.0.1:${proxyPort}/api/v1/captures`;
    for(mode of ['after_save','before_save','persistent','changed_prefix','wrong_current','bad_json','http503','abandoned']){
      faulted=false;puts=[];gets=0;
      const capture=new window.LectureClassroomCapture(base,'upload fault fixture',()=>{},null,15);
      activeCapture=capture;
      capture.saved=await capture.json('',{capture_id:capture.id,title:capture.title});capture.phase='recording';
      const sources=[wav(13),wav(29),wav(47)],started=performance.now();
      for(let sequence=0;sequence<3;sequence++){
        capture.queue.push({sequence,blob:new Blob([sources[sequence]],{type:'audio/wav'}),samples:240000});capture.next++;
        await capture.pump();if(capture.failed||capture.abandoned)break;
      }
      const continued=capture.phase==='recording'&&!capture.failed&&!capture.abandoned,retained=capture.queue.length;
      const expectedSuccess=['after_save','before_save'].includes(mode);
      if(!baseline)assert.equal(continued,expectedSuccess,mode);
      const stored=await(await fetch(`${upstream}/api/v1/captures/${capture.id}`)).json();
      let verified=0;
      for(const chunk of stored.chunks){const bytes=Buffer.from(await(await fetch(`${upstream}/api/v1/captures/${capture.id}/chunks/${chunk.sequence}/audio`)).arrayBuffer());
        assert.ok(bytes.equals(sources[chunk.sequence]));assert.equal(sha(bytes),chunk.sha256);verified++;
      }
      if(continued){assert.equal(stored.chunk_count,3);assert.equal(retained,0);capture.flushed=true;capture.phase='pending';await capture.pump();assert.equal(capture.phase,'done');}
      if(!baseline){if(mode==='after_save')assert.equal(puts.filter(n=>n===1).length,1);
        if(mode==='before_save')assert.equal(puts.filter(n=>n===1).length,2);
        if(!expectedSuccess){assert.ok(mode==='abandoned'?capture.abandoned:capture.failed);assert.equal(retained,1);assert.equal(capture.saved.chunk_count,1);}
        if(['changed_prefix','bad_json','http503'].includes(mode))assert.equal(gets,0);
      }
      report.items.push({fault:mode,continued_recording:continued,stored_chunks:stored.chunk_count,
        verified_audio_chunks:verified,unconfirmed_chunks_retained:retained,put_sequences:[...puts],reconciliation_gets:gets,
        elapsed_seconds:(performance.now()-started)/1000,final_phase:capture.phase,failed:capture.failed,abandoned:capture.abandoned===true});
      capture.abandon();
    }
    assert.equal(proxyFailure,null);
  }finally{
    proxy.closeAllConnections();if(proxy.listening)await new Promise(r=>proxy.close(r));
    if(backend.exitCode===null){let timer;const exited=new Promise(r=>backend.once('exit',r));backend.kill('SIGTERM');
      await Promise.race([exited,new Promise(r=>{timer=setTimeout(()=>{backend.kill('SIGKILL');r();},5000);})]);clearTimeout(timer);await exited;}
    fs.rmSync(directory,{recursive:true,force:true});
  }
  fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify(report));
}
main().catch(error=>{console.error(error);process.exitCode=1;});

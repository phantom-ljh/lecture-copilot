'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
async function scenario(asr) {
 const html=fs.readFileSync('src/lecture_copilot/web/index.html','utf8'),elements=new Map();
 for(const [,id] of html.matchAll(/\bid="([^"]+)"/g))elements.set(id,{checked:false,disabled:false,value:'en',textContent:'',events:{},addEventListener(event,handler){this.events[event]=handler;}});
 const get=id=>{assert.ok(elements.has(id),`missing UI hook ${id}`);return elements.get(id);};
 const window={LectureClassroomLiveClient:{},addEventListener(){}};
 const context={window,document:{getElementById:get},URL,AbortSignal,location:{href:'https://example.test/',origin:'https://example.test'},
  fetch:async()=>Response.json({captures_url:'/api/v1/captures',asr_available:asr,translation_available:true,summary_available:true,preview_available:true,
   asr_timeout_seconds:90,translation_timeout_seconds:60,summary_timeout_seconds:90})};
 vm.runInNewContext(fs.readFileSync('src/lecture_copilot/web/classroom-live.js','utf8'),context);
 await new Promise(r=>setImmediate(r));
 assert.equal(get('classroom-live-enabled').checked,false);assert.equal(get('classroom-live-translate').checked,false);
 assert.equal(get('classroom-live-translate').disabled,!asr);
 if(asr){
  get('classroom-live-translate').checked=true;get('classroom-live-translate').events.change();
  assert.equal(get('classroom-live-enabled').checked,true);
  assert.ok(get('classroom-live-summary').textContent.includes('自动识别'));
  get('classroom-live-summarize').checked=true;get('classroom-live-preview').checked=true;
  get('classroom-live-enabled').checked=false;get('classroom-live-enabled').events.change();
  for(const id of ['classroom-live-translate','classroom-live-summarize','classroom-live-preview'])assert.equal(get(id).checked,false);
 }
}
(async()=>{await scenario(true);await scenario(false);console.log('classroom option dependencies passed');})().catch(e=>{console.error(e);process.exit(1);});

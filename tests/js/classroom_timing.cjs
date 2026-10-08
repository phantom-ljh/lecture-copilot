'use strict';
const assert=require('node:assert/strict');
const {TimingLog,queueTrend}=require('../../src/lecture_copilot/web/classroom-live-client.js');
(async()=>{
 let now=0;const log=new TimingLog(()=>now),owner=new AbortController();
 await log.measure('asr',0,15,owner,async()=>{now+=2000;return {raw_text:'PRIVATE'};});
 await log.measure('translation',1,15,owner,async()=>{now+=3000;return {translated_text:'PRIVATE'};});
 assert.equal(log.snapshot().latest_pair,null); // Never combine unrelated windows.
 await log.measure('translation',0,15,owner,async()=>{now+=4000;return {};});
 assert.equal(log.snapshot().latest_pair.request_wait_seconds,6);
 await assert.rejects(log.measure('asr',2,15,owner,async()=>{now+=1000;throw Error('PRIVATE error/path');}));
 await log.measure('translation',2,15,owner,async()=>null);
 const cancelled=new AbortController();
 await log.measure('asr',3,15,cancelled,async()=>{cancelled.abort();return {};});
 assert.deepEqual(log.snapshot().counts,{completed:3,failed:2,cancelled:1});
 assert.equal(JSON.stringify(log.snapshot()).includes('PRIVATE'),false);
 const external=log.snapshot();external.recent[0].wait_seconds=999;
 assert.equal(log.snapshot().recent[0].wait_seconds,2);
 for(let n=0;n<500;n++)await log.measure('asr',n,15,owner,async()=>{now++;return {};});
 assert.equal(log.snapshot().recent.length,32);assert.equal(log.snapshot().counts.completed,503);
 assert.equal(log.snapshot().latest_pair,null); // Evicted timings are not fabricated.
 assert.equal(queueTrend([15,30]),'insufficient');assert.equal(queueTrend([15,30,45]),'growing');
 assert.equal(queueTrend([45,30,15]),'shrinking');assert.equal(queueTrend([15,15,15]),'steady_or_mixed');
 console.log('classroom timing checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

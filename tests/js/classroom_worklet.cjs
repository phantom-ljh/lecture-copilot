"use strict";
const assert = require("node:assert/strict"), fs = require("node:fs");
let Processor;
const messages = [];
class Base { constructor() { this.port = {postMessage: message => messages.push(message)}; } }
// Execute trusted repository code with host built-ins, as the worklet does.
// Keeping the full 16kHz/two-hour sample stream avoids shortcutting endurance bounds.
new Function("AudioWorkletProcessor", "sampleRate", "registerProcessor",
  fs.readFileSync("src/lecture_copilot/web/classroom-worklet.js", "utf8"))(
  Base, 16000, (name, Type) => { assert.equal(name, "classroom-pcm"); Processor = Type; }
);

let passed = 0;
function test(name, fn) { messages.length = 0; fn(); passed++; console.log(name); }
test("exact segment boundary preserves every sample and stereo mixing", () => {
  const processor = new Processor();
  const a = new Float32Array(480017), b = new Float32Array(a.length);
  for (let i = 0; i < a.length; i++) { a[i] = i % 2 ? -0.5 : 1; b[i] = i % 2 ? 0.5 : 1; }
  processor.process([[a, b]]);
  assert.equal(messages.length, 1);
  assert.equal(new Int16Array(messages[0].buffer).length, 480000);
  assert.equal(new Int16Array(messages[0].buffer)[0], 32767);
  assert.equal(new Int16Array(messages[0].buffer)[1], 0);
  processor.port.onmessage({data: "stop"});
  assert.deepEqual(messages.map(message => message.type), ["samples", "samples", "stopped"]);
  assert.equal(new Int16Array(messages[1].buffer).length, 17);
  assert.equal(new Int16Array(messages[1].buffer)[0], 32767);
  processor.process([[a]]); assert.equal(messages.length, 3);
});
test("empty capture emits only stop acknowledgement", () => {
  const processor = new Processor(); processor.process([[]]); processor.port.onmessage({data: "stop"});
  assert.deepEqual(messages.map(message => message.type), ["stopped"]);
});
test("negative clipping, partial tail and repeated stop never duplicate PCM", () => {
  const processor = new Processor(); processor.process([[new Float32Array([-2, -1, 0, 1, 2])]]);
  processor.port.onmessage({data: "stop"}); processor.port.onmessage({data: "stop"});
  assert.deepEqual(Array.from(new Int16Array(messages[0].buffer)), [-32768, -32768, 0, 32767, 32767]);
  assert.deepEqual(messages.map(message => message.type), ["samples", "stopped", "stopped"]);
});
test("two hour sample ceiling drops no in-limit samples or adds later input", () => {
  const processor = new Processor();
  processor.total = 16000 * 7200 - 3;
  processor.process([[new Float32Array([1, 1, 1, 1, 1])]]);
  assert.equal(processor.total, 16000 * 7200);
  assert.equal(new Int16Array(messages[0].buffer).length, 3);
  assert.equal(messages[1].type, "limit");
  processor.process([[new Float32Array([1])]]); assert.equal(messages.length, 2);
});
test("worklet itself caps queued segments when the main thread cannot acknowledge", () => {
  const processor = new Processor(); const input = new Float32Array(480000);
  for (let i = 0; i < 6; i++) processor.process([[input]]);
  assert.equal(messages.filter(message => message.type === "samples").length, 3);
  assert.equal(messages.at(-1).type, "backpressure");
  assert.equal(processor.total, 3 * 480000);
  processor.port.onmessage({data: "saved"}); processor.process([[input]]);
  assert.equal(processor.total, 3 * 480000); // A stopped capture never silently resumes.
});
test("acknowledgements replenish bounded credits during ordinary capture", () => {
  const processor = new Processor(); const input = new Float32Array(480000);
  for (let i = 0; i < 5; i++) {
    processor.process([[input]]); processor.port.onmessage({data: "saved"});
  }
  assert.equal(messages.length, 5); assert.equal(processor.stopped, false);
  assert.equal(processor.credits, 3);
});
for (const seconds of [10,15,30]) test(`two hour PCM at ${seconds}s cadence has no loss and fixed buffer`, () => {
  const size=16000*seconds, count=7200/seconds;
  const processor = new Processor({processorOptions:{segmentSeconds:seconds}}), input = new Float32Array(size).fill(0.25);
  let samples = 0;
  for (let n = 0; n < count; n++) {
    processor.process([[input]]);
    assert.equal(messages.length, n===count-1 ? 2 : 1);assert.equal(messages[0].type, "samples");
    if(messages.length===2)assert.equal(messages[1].type,"limit");
    const pcm = new Int16Array(messages[0].buffer);
    assert.equal(pcm.length, size);assert.equal(pcm[0], 8192);assert.equal(pcm.at(-1), 8192);
    samples += pcm.length;messages.length = 0;
    processor.port.onmessage({data: "saved"});
    assert.equal(processor.buffer.length, size);assert.equal(processor.used, 0);
    assert.equal(processor.credits, 3);assert.equal(processor.stopped, n===count-1);
  }
  processor.port.onmessage({data: "stop"});
  assert.deepEqual(messages.map(m => m.type), ["stopped"]);
  assert.equal(samples, 16000 * 7200);assert.equal(processor.total, samples);
});
test("input quality flags are numeric, bounded and reset at segment boundaries", () => {
  const processor = new Processor({processorOptions:{segmentSeconds:10}});
  processor.process([[new Float32Array([0,0,2,NaN])]]);processor.port.onmessage({data:"stop"});
  assert.equal(messages[0].quality.sample_count,4);assert.equal(messages[0].quality.clipped_samples,1);
  assert.equal(messages[0].quality.invalid_samples,1);assert.equal(messages[0].quality.rms,0.5);
  assert.deepEqual(Array.from(new Int16Array(messages[0].buffer)),[0,0,32767,0]);
  assert.equal(processor.energy,0);assert.equal(processor.clipped,0);assert.equal(processor.invalid,0);
});

test('preview copies bounded windows, preserves stable PCM and has independent credits', () => {
  const processor=new Processor({processorOptions:{segmentSeconds:15,preview:true}}), block=new Float32Array(48000).fill(0.25);
  for(let n=0;n<5;n++){
    processor.process([[block]]);
    const preview=messages.filter(m=>m.type==='preview').at(-1);
    if(preview.type==='preview'){
      assert.equal(preview.start_sample,[0,0,0,48000,96000][n]);
      assert.equal(new Int16Array(preview.buffer).length,Math.min((n+1)*48000,144000));
      new Int16Array(preview.buffer).fill(-32768);
      processor.port.onmessage({data:'preview-done'});
    }
  }
  const stable=messages.find(m=>m.type==='samples');
  assert.equal(new Int16Array(stable.buffer).length,240000);
  assert.ok(new Int16Array(stable.buffer).every(v=>v===8192));
  assert.equal(messages.filter(m=>m.type==='preview').length,5);
  assert.equal(processor.credits,2);
  processor.port.onmessage({data:'stop'});const before=messages.length;
  processor.process([[block]]);assert.equal(messages.length,before);
});
test('unacknowledged preview does not block durable sample emission',()=>{
  const processor=new Processor({processorOptions:{segmentSeconds:15,preview:true}});
  processor.process([[new Float32Array(240000*3).fill(0.25)]]);
  assert.equal(messages.filter(m=>m.type==='preview').length,1);
  assert.equal(messages.filter(m=>m.type==='samples').length,3);
  assert.equal(messages.at(-1).type,'backpressure');
});
for(const seconds of [10,15,30])test(`rolling preview preserves exact PCM across ${seconds}s durable boundaries`,()=>{
 const processor=new Processor({processorOptions:{segmentSeconds:seconds,preview:true}});
 const expected=new Int16Array(93*16000);let prior=0,stable=0;
 for(let second=0;second<93;second++){
  const block=new Float32Array(16000);
  for(let i=0;i<block.length;i++){
   block[i]=((second*17+i)%101-50)/64;
   expected[second*16000+i]=Math.round(block[i]*(block[i]<0?32768:32767));
  }
  processor.process([[block]]);
  const previews=messages.filter(m=>m.type==='preview');
  if(previews.length>prior){
   const preview=previews.at(-1),count=Math.min((second+1)*16000,144000);
   assert.equal(preview.start_sample,(second+1)*16000-count);
   assert.deepEqual(new Int16Array(preview.buffer),expected.slice(preview.start_sample,preview.start_sample+count));
   assert.equal(previews.length,(second+1)/3);prior=previews.length;
   processor.port.onmessage({data:'preview-done'});
  }
  const chunks=messages.filter(m=>m.type==='samples');
  if(chunks.length>stable){
   assert.deepEqual(new Int16Array(chunks.at(-1).buffer),expected.slice(stable*seconds*16000,(stable+1)*seconds*16000));
   stable++;processor.port.onmessage({data:'saved'});
  }
 }
 assert.equal(prior,31);assert.equal(processor.previewBuffer.length,144000);
 processor.port.onmessage({data:'stop'});
});
test('disabled preview allocates no rolling PCM buffer',()=>{
 const processor=new Processor();assert.equal(processor.previewBuffer,null);
});
console.log(`${passed} classroom worklet checks passed`);

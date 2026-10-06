"""Deterministic browser audio DSP contract, without a microphone or ASR model."""

import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "lecture_copilot" / "web"


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for audio DSP verification")
def test_pcm_processor_channel_mix_clipping_variable_blocks_and_silence():
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
let Processor; const batches = [];
const scope = {
  AudioWorkletProcessor: class {constructor() {this.port = {postMessage(buffer) {
    batches.push(new Int16Array(structuredClone(buffer, {transfer: [buffer]})));
  }};}},
  registerProcessor(name, type) {assert.equal(name, 'lecture-pcm'); Processor = type;},
  Int16Array, Math,
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), scope);
const processor = new Processor();
assert.equal(processor.process([[]]), true);
const stereo = [new Float32Array([2, -2, 0.5, -0.5]), new Float32Array([2, -2, -0.5, 0.5])];
processor.process([stereo]);
const output = new Float32Array(4096);
processor.process([[new Float32Array(4092).fill(0.5)]], [[output]]);
assert.equal(batches.length, 1);
assert.deepEqual([...batches[0].slice(0, 5)], [32767, -32768, 0, 0, 16384]);
assert.ok(output.every(value => value === 0)); // Never echo the microphone.
// Transfer detaches the old buffer; a second batch must allocate a new buffer.
processor.process([[new Float32Array(8192).fill(-0.5)]]);
assert.equal(batches.length, 3);
assert.ok(batches[1].every(value => value === -16384));
"""
    subprocess.run(
        ["node", "-e", script, str(WEB / "pcm-capture.js")],
        check=True,
        capture_output=True,
        timeout=10,
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for rolling PCM verification")
def test_rolling_pcm_wraparound_oversized_packets_and_snapshot_independence():
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const scope = {window: {}, Int16Array, Number, RangeError, TypeError};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), scope);
const Window = scope.window.LecturePCMWindow, ring = new Window(17);
let all = [], total = 0;
for (let i = 0; i < 1000; i++) {
  const part = Int16Array.from({length: (i * 13) % 47}, (_, j) => (i + j) % 30000);
  const previous = ring.snapshot(), previousValues = [...previous.samples];
  ring.append(part); total += part.length; all = all.concat([...part]).slice(-17);
  const snapshot = ring.snapshot();
  assert.deepEqual([...snapshot.samples], all);
  assert.equal(snapshot.start_sample, total - all.length);
  assert.equal(snapshot.end_sample, total);
  assert.equal(ring.samples.byteLength, 34);
  assert.deepEqual([...previous.samples], previousValues); // A pending upload cannot be overwritten.
}
assert.throws(() => new Window(480001), RangeError);
assert.throws(() => new Window(0), RangeError);
assert.throws(() => ring.append(new Float32Array(1)), TypeError);
"""
    subprocess.run(
        ["node", "-e", script, str(WEB / "pcm-window.js")],
        check=True, capture_output=True, timeout=10,
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for caption window verification")
def test_long_caption_windows_overlap_gaps_wav_budget_and_final_raw_result():
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const requests = [], previews = []; let final = null, node;
class Context {
  constructor() {this.sampleRate = 16000; this.state = 'running'; this.audioWorklet = {addModule: async () => {}};}
  createMediaStreamSource() {return {connect() {}, disconnect() {}};}
  async resume() {} async close() {this.state = 'closed';}
}
const scope = {window: {}, Int16Array, DataView, ArrayBuffer, Blob, FormData, AbortController,
  DOMException, Date, Number, Math, RangeError, TypeError, AudioContext: Context,
  setTimeout, clearTimeout, setInterval() {return 1;}, clearInterval() {},
  AudioWorkletNode: class {
    constructor() {this.port = {close() {}}; node = this;}
    connect() {} disconnect() {}
  },
  fetch: async (url, options) => {
    const file = options.body.get('file'); requests.push(file);
    const buffer = await file.arrayBuffer(); const view = new DataView(buffer);
    const duration = file.name.endsWith('.wav') ? (view.byteLength - 44) / 32000 : 120;
    const result = {raw_text: ' Raw window.', corrected_text: null, duration_seconds: duration, segments: []};
    return {ok: true, json: async () => result};
  },
};
for (const file of process.argv.slice(1)) vm.runInNewContext(fs.readFileSync(file, 'utf8'), scope);
const flush = async () => {await new Promise(resolve => setImmediate(resolve));};
(async () => {
  const live = new scope.window.LectureLiveCaptions({url: '/transcribe', timeout: 180, language: 'en',
    onStatus() {}, onBusy() {}, onPreview: (result, revision) => previews.push(revision), onFinal: result => {final = result;}});
  await live.begin({});
  const feed = seconds => {
    // Known ascending-second PCM lets the test check exact retained audio boundaries.
    for (let second = 0; second < seconds; second++) {
      const samples = new Int16Array(16000).fill(live.window.total / 16000);
      node.port.onmessage({data: samples.buffer});
    }
  };
  feed(32); live.preview(); while (live.busy) await flush();
  feed(8); live.preview(); while (live.busy) await flush();
  feed(40); live.preview(); while (live.busy) await flush();
  assert.equal(previews.length, 3);
  assert.deepEqual(JSON.parse(JSON.stringify(previews.map(p => p.window))), [
    {start_seconds: 20, end_seconds: 32}, {start_seconds: 28, end_seconds: 40},
    {start_seconds: 68, end_seconds: 80},
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(previews[0].gap_before)), {start_seconds: 0, end_seconds: 20});
  assert.equal(previews[1].gap_before, null); // Normal overlapping windows have no gap.
  assert.deepEqual(JSON.parse(JSON.stringify(previews[2].gap_before)), {start_seconds: 40, end_seconds: 68});
  for (let i = 0; i < requests.length; i++) {
    assert.equal(requests[i].size, 384044); // Always 12 seconds, even at 80 seconds of capture.
    const view = new DataView(await requests[i].arrayBuffer());
    assert.equal(view.getUint32(24, true), 16000);
    assert.equal(view.getUint32(40, true), 384000);
    assert.equal(view.getInt16(44, true), previews[i].window.start_seconds);
    assert.equal(view.getInt16(view.byteLength - 2, true), previews[i].window.end_seconds - 1);
  }
  const original = new Blob(['original encoded recording'], {type: 'audio/webm'});
  live.finish(original, 'original.webm'); while (live.busy) await flush();
  assert.equal(await requests[3].text(), 'original encoded recording');
  assert.equal(live.window, null);
  assert.equal(live.history.mode, 'periodic-windowed');
  assert.equal(live.history.schema_version, '2');
  assert.equal(live.history.revisions[3].window, null);
  assert.equal(live.history.revisions[3].result, final);
  assert.equal(final.raw_text, ' Raw window.');
  assert.equal(final.corrected_text, null);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    subprocess.run(
        ["node", "-e", script, str(WEB / "pcm-window.js"), str(WEB / "live-captions.js")],
        check=True, capture_output=True, timeout=10,
    )


@pytest.mark.parametrize("enabled", [False, True])
def test_caption_requests_carry_explicit_course_hint_mode(enabled):
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const enabled = process.argv[3] === 'true'; let uploaded;
const scope = {window:{}, Int16Array, DataView, ArrayBuffer, Number, RangeError, TypeError,
  Blob, FormData, AbortController, Date, DOMException, setTimeout, clearTimeout,
  fetch: async (url, options) => {uploaded = options.body; return {ok:true, json:async () => ({
    raw_text:' native', duration_seconds:1, segments:[]})};}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), scope);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), scope);
const captions = new scope.window.LectureLiveCaptions({url:'/audio/transcribe', timeout:10,
  language:'en', course:{course_id:'pinned-course', course_version:4}, useCourseHints:enabled,
  onFinal(){}, onStatus(){}, onBusy(){}});
(async () => {
 await captions.request({kind:'final',blob:new Blob(['audio']), filename:'final.wav'});
 assert.equal(uploaded.get('use_course_hints'), enabled ? 'true' : null);
 assert.equal(uploaded.get('course_id'), 'pinned-course');
 assert.equal(uploaded.get('course_version'), '4');
 assert.equal(captions.history.revisions.length, 1);
})().catch(error => {console.error(error); process.exitCode=1;});
"""
    subprocess.run(["node", "-e", script, str(WEB / "pcm-window.js"),
                    str(WEB / "live-captions.js"), str(enabled).lower()],
                   check=True, capture_output=True, timeout=10)


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for slow-request verification")
def test_slow_caption_catches_up_without_timer_duplicate_or_final_starvation():
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const requests = [], previews = [];
const scope = {window: {}, Int16Array, Number, RangeError, TypeError, DataView, ArrayBuffer,
  Blob, FormData, AbortController, DOMException, Date, setTimeout, clearTimeout, clearInterval,
  fetch: (url, options) => new Promise(resolve => requests.push({options, resolve}))};
for (const file of process.argv.slice(1)) vm.runInNewContext(fs.readFileSync(file, 'utf8'), scope);
const live = new scope.window.LectureLiveCaptions({url:'/transcribe', timeout:10, language:'en',
  onStatus(){}, onBusy(){}, onPreview(result, revision){previews.push(revision);}, onFinal(){}});
const feed = seconds => live.window.append(new Int16Array(seconds * 16000));
const flush = () => new Promise(resolve => setImmediate(resolve));
const release = i => requests[i].resolve({ok:true, json:async()=>({raw_text:'raw', duration_seconds:4})});
(async () => {
  feed(3); live.preview(); assert.equal(requests.length, 0);
  feed(1); live.preview(); assert.equal(requests.length, 1);
  feed(20); live.preview(); assert.equal(requests.length, 1); // No queue while busy.
  release(0); await flush();
  assert.equal(requests.length, 2); // Catch up without another timer.
  assert.equal(requests[1].options.body.get('file').size, 384044);
  release(1); await flush();
  assert.equal(requests.length, 2); // Never resubmit unchanged audio.
  assert.equal(previews[1].window.start_seconds, 12);
  assert.equal(previews[1].gap_before.end_seconds, 12);
  feed(4); live.preview(); feed(20);
  live.finish(new Blob(['complete']), 'complete.webm');
  release(2); await flush();
  assert.equal(requests.length, 4);
  assert.equal(requests[3].options.body.get('file').name, 'complete.webm');
  release(3); await flush(); assert.equal(live.active, false);
  const statuses = [];
  const failed = new scope.window.LectureLiveCaptions({url:'/transcribe', timeout:10, language:'en',
    onStatus(message){statuses.push(message);}, onBusy(){}, onPreview(){}, onFinal(){}});
  failed.window.append(new Int16Array(4 * 16000)); failed.preview();
  assert.match(statuses.at(-1), /正在识别/);
  requests[4].resolve({ok:false, status:502}); await flush();
  assert.equal(failed.capturing, false); assert.equal(failed.window, null);
  assert.equal(failed.history.failures.length, 1);
  assert.equal(failed.history.failures[0].http_status, 502);
  assert.equal(failed.history.failures[0].window.end_seconds, 4);
  assert.ok(failed.history.failures[0].service_wait_seconds >= 0);
  assert.match(statuses.at(-1), /HTTP 502.*预览已暂停/);
  assert.ok(previews[0].service_wait_seconds >= 0);
})().catch(error => {console.error(error); process.exitCode=1;});
"""
    result = subprocess.run(
        ["node", "-e", script, str(WEB / "pcm-window.js"), str(WEB / "live-captions.js")],
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

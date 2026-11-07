"use strict";
const assert = require("node:assert/strict"), {createHash, webcrypto} = require("node:crypto");
if (!global.crypto) global.crypto = webcrypto;
const {header, validate, assemble} = require("../../src/lecture_copilot/web/classroom-whole-audio.js");
const id = "3eebc413-c5e8-4f84-8c47-2d46ac8a71e3";
const hash = data => createHash("sha256").update(data).digest("hex");
function fixture(counts = [3, 2, 1]) {
  let samples = 0;
  const files = counts.map((count, sequence) => {
    const data = Buffer.alloc(44 + count * 2); Buffer.from(header(count)).copy(data);
    for (let i = 0; i < count; i++) data.writeInt16LE((sequence % 320) * 100 - i, 44 + i * 2);
    return data;
  });
  const record = {capture_id: id, state: "interrupted", sample_rate: 16000, chunk_count: counts.length,
    total_samples: counts.reduce((a, b) => a + b, 0), chunks: counts.map((count, sequence) => {
      const chunk = {sequence, start_sample: samples, sample_count: count, size_bytes: files[sequence].length, sha256: hash(files[sequence])};
      samples += count; return chunk;
    })};
  return {files, record};
}
const signal = () => new AbortController().signal;
(async () => {
  const {files, record} = fixture(), original = JSON.stringify(record), seen = [], progress = [];
  global.fetch = async (url, options) => {
    assert.equal(options.cache, "no-store"); assert.equal(options.redirect, "error");
    const sequence = Number(url.match(/chunks\/(\d+)\/audio$/)[1]); seen.push(sequence);
    return new Response(files[sequence], {headers: {"Content-Type": "audio/wav", "Content-Length": String(files[sequence].length)}});
  };
  const output = await assemble("/api/v1/captures", record, signal(), (...x) => progress.push(x));
  assert.deepEqual(Buffer.from(await output.blob.arrayBuffer()), Buffer.concat([Buffer.from(header(6)), ...files.map(x => x.subarray(44))]));
  assert.deepEqual(seen, [0, 1, 2]); assert.deepEqual(progress, [[1, 3], [2, 3], [3, 3]]);
  assert.equal(JSON.stringify(record), original); assert.deepEqual(output.manifest.capture, record);
  assert.equal(output.manifest.output.size_bytes, 56);
  assert.deepEqual(output.manifest.chunks.map(x => x.output_pcm_byte_offset), [44, 50, 54]);
  assert.deepEqual(output.manifest.chunks.map(x => x.original_wav_sha256), files.map(hash));
  for (const mutate of [x => {x.state = "open";}, x => {x.total_samples++;}, x => {x.chunks[1].start_sample++;},
    x => {x.chunks[1].sequence = 0;}, x => {x.chunks[1].sha256 = "wrong";}, x => {x.chunk_count = 241;},
    x => {x.total_samples = 115200001;}, x => {x.chunks[0].sample_count = 480001;},
    x => {x.capture_id = "../../evil";}, x => {x.sample_rate = 8000;}, x => {x.chunks[0].sample_count = 0;}]) {
    const bad = structuredClone(record); mutate(bad); assert.throws(() => validate(bad));
  }
  assert.throws(() => header(115200001)); assert.throws(() => header(1.5));
  assert.equal(new DataView(header(115200000)).getUint32(40, true), 230400000);
  const maximum = {...record, chunk_count: 240, total_samples: 115200000,
    chunks: Array.from({length: 240}, (_, sequence) => ({sequence, start_sample: sequence * 480000,
      sample_count: 480000, size_bytes: 960044, sha256: "a".repeat(64)}))};
  assert.equal(validate(maximum).total_samples, 115200000);
  const extended = fixture(Array(360).fill(1));
  seen.length = 0;
  global.fetch = async url => new Response(extended.files[Number(url.match(/chunks\/(\d+)\/audio$/)[1])],
    {headers: {"Content-Type": "audio/wav"}});
  const hourOutput = await assemble("/api/v1/captures", extended.record, signal());
  assert.equal(hourOutput.manifest.chunks.length, 360);
  assert.equal(hourOutput.manifest.chunks.at(-1).sequence, 359);
  assert.equal(hourOutput.blob.size, 44 + 720);
  global.fetch = async url => {
    const sequence = Number(url.match(/chunks\/(\d+)\/audio$/)[1]); seen.push(sequence);
    return new Response(files[sequence], {headers: {"Content-Type": "audio/wav"}});
  };
  const changed = structuredClone(record);
  const pinned = await assemble("/api/v1/captures", changed, signal(), done => {
    if (done === 1) changed.chunks[1].sha256 = "c".repeat(64);
  });
  assert.equal(pinned.manifest.capture.chunks[1].sha256, record.chunks[1].sha256);
  const controller = new AbortController(); seen.length = 0;
  await assert.rejects(assemble("/api/v1/captures", record, controller.signal, () => controller.abort()), {name: "AbortError"});
  assert.deepEqual(seen, [0]);
  const cancelled = new AbortController(); cancelled.abort(); seen.length = 0;
  await assert.rejects(assemble("/api/v1/captures", record, cancelled.signal), {name: "AbortError"}); assert.deepEqual(seen, []);
  for (const corrupt of [false, true]) {
    seen.length = 0;
    const badFiles = files.map(x => Buffer.from(x)); badFiles[1][corrupt ? 24 : 44] ^= 1;
    const badRecord = structuredClone(record);
    // Even an internally matching hash cannot make a noncanonical WAV acceptable.
    if (corrupt) badRecord.chunks[1].sha256 = hash(badFiles[1]);
    global.fetch = async url => {
      const sequence = Number(url.match(/chunks\/(\d+)\/audio$/)[1]); seen.push(sequence);
      return new Response(badFiles[sequence], {headers: {"Content-Type": "audio/wav"}});
    };
    await assert.rejects(assemble("/api/v1/captures", badRecord, signal()), /校验失败/); assert.deepEqual(seen, [0, 1]);
  }
  // A missing later source must fail; already-read prefix is never exposed.
  global.fetch = async url => /chunks\/0\//.test(url) ? new Response(files[0], {headers: {"Content-Type": "audio/wav"}}) : new Response(null, {status: 404});
  await assert.rejects(assemble("/api/v1/captures", record, signal()), /不存在/);
  const late = new AbortController();
  global.fetch = async () => {late.abort(); return new Response(files[0], {headers: {"Content-Type": "audio/wav"}});};
  await assert.rejects(assemble("/api/v1/captures", record, late.signal), {name: "AbortError"});
  console.log("whole PCM bytes, serial verified sources, timeline/limits, corruption and cancellation passed");
})().catch(error => {console.error(error); process.exitCode = 1;});

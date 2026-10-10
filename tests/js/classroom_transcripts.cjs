"use strict";
const assert = require("node:assert/strict");
const {index, result, Queue} = require("../../src/lecture_copilot/web/classroom-transcript-client.js");
const id = "3eebc413-c5e8-4f84-8c47-2d46ac8a71e3", sha = "a".repeat(64), digest = "b".repeat(64);
const record = {capture_id: id, state: "completed", chunk_count: 3, chunks: Array.from({length: 3}, (_, sequence) => ({
  sequence, start_sample: sequence * 480000, sample_count: 480000, size_bytes: 960044, sha256: sha
}))};
const config = {captures_url: "/api/v1/captures", asr_timeout_seconds: 10};
function receipt(sequence, language = "en") {
  return {capture_id: id, sequence, requested_language: language, start_sample: sequence * 480000,
    sample_count: 480000, created_at: "2026-10-03T00:00:00Z", result_sha256: digest,
    result: {source: {sha256: sha, size_bytes: 960044, filename: `classroom-${id}-${String(sequence).padStart(3, "0")}.wav`},
      engine: "fixture", model_name: "fixture", language: "en", course: null, corrected_text: null,
      sample_rate: 16000, channels: 1, duration_seconds: 30, inference_seconds: 0,
      segments: [{start_seconds: 1, end_seconds: 2, text: " original "}], raw_text: " original "}};
}
function progress(sequences = []) { return {capture_id: id, language: "en", chunk_count: 3,
  completed: sequences.map(sequence => ({sequence, source_sha256: sha, result_sha256: digest}))}; }
let passed = 0;
async function test(name, fn) { await fn(); passed++; console.log(name); }
(async () => {
  await test("index validates exact capture, language, source and ordered unique sequences", () => {
    assert.equal(index(record, "en", progress([0, 2])).completed.length, 2);
    for (const mutate of [x => { x.capture_id = "wrong"; }, x => { x.language = "zh"; },
      x => { x.chunk_count = 2; }, x => { x.completed.push({...x.completed[0]}); },
      x => { x.completed[0].source_sha256 = "c".repeat(64); }]) {
      const value = progress([0]); mutate(value); assert.throws(() => index(record, "en", value));
    }
  });
  await test("raw result preserves whitespace, metadata and source sample offset", () => {
    const value = receipt(1); assert.equal(result(record, "en", value).start_sample, 480000);
    assert.equal(value.result.raw_text, " original ");
  });
  await test("bound hints must match progress and English receipts; automatic mode stays unprompted", () => {
    const hints = {policy: "confirmed-labels-v1", course: {course_version: 2}, phrases: [{text: "Depreciation"}]};
    const bound = {...record, decoding_hints: hints}, value = receipt(0);
    value.result.decoding_hints = structuredClone(hints);
    assert.equal(result(bound, "en", value), value);
    assert.throws(() => result(record, "en", value));
    assert.throws(() => result(bound, "en", receipt(0)));
    value.result.decoding_hints.course.course_version = 3;
    assert.throws(() => result(bound, "en", value));
    assert.equal(result(bound, "auto", receipt(0, "auto")).result.decoding_hints, undefined);
    assert.throws(() => index(bound, "en", progress()));
    assert.equal(index(bound, "en", {...progress(), decoding_hints: hints}).decoding_hints, hints);
  });
  await test("malformed sources and changed raw text are rejected", () => {
    for (const mutate of [x => { x.sequence = 720; }, x => { x.start_sample = 0; },
      x => { x.result.source.size_bytes = 10; }, x => { x.result.raw_text = "invention"; },
      x => { x.result.corrected_text = "invention"; }, x => { x.result.course = {}; },
      x => { x.result.duration_seconds = 29; }, x => { x.result.language = "zh"; },
      x => { x.result.segments[0].start_seconds = -1; }, x => { x.result.segments[0].end_seconds = 32; },
      x => { x.result.segments[0].text = "x".repeat(10001); }]) {
      const value = receipt(1); mutate(value); assert.throws(() => result(record, "en", value));
    }
  });
  await test("queue skips persisted results and only issues serial ordered missing requests", async () => {
    const calls = []; let inflight = 0, maximum = 0;
    global.fetch = async (url, options) => {
      if (url.includes("/transcripts?")) return Response.json(progress([0]));
      const sequence = Number(url.split("/chunks/")[1].split("/")[0]); calls.push(sequence);
      inflight++; maximum = Math.max(maximum, inflight); await Promise.resolve(); inflight--;
      assert.equal(options.cache, "no-store"); assert.equal(options.redirect, "error");
      return Response.json(receipt(sequence));
    };
    const queue = new Queue(config, record, "en", () => {}); await queue.run();
    assert.deepEqual(calls, [1, 2]); assert.equal(maximum, 1); assert.equal(queue.completed.size, 3);
  });
  await test("failure stops later chunks and a fresh queue resumes missing results", async () => {
    const stored = new Set(), calls = []; let failure = true;
    global.fetch = async url => {
      if (url.includes("/transcripts?")) return Response.json(progress(Array.from(stored)));
      const sequence = Number(url.split("/chunks/")[1].split("/")[0]); calls.push(sequence);
      if (sequence === 1 && failure) return Response.json({}, {status: 502});
      stored.add(sequence); return Response.json(receipt(sequence));
    };
    let queue = new Queue(config, record, "en", () => {}); await queue.run();
    assert.deepEqual(calls, [0, 1]); assert.equal(queue.completed.size, 1); assert.match(queue.error, /识别失败/);
    failure = false; queue = new Queue(config, record, "en", () => {}); await queue.run();
    assert.deepEqual(calls, [0, 1, 1, 2]); assert.equal(queue.completed.size, 3);
  });
  await test("cancelled late response cannot advance queue or dispatch another chunk", async () => {
    let release, began; const ready = new Promise(resolve => { began = resolve; }); const calls = [];
    global.fetch = async url => {
      if (url.includes("/transcripts?")) return Response.json(progress());
      calls.push(0); began(); await new Promise(resolve => { release = resolve; }); return Response.json(receipt(0));
    };
    const queue = new Queue(config, record, "en", () => {}), run = queue.run(); await ready;
    queue.cancel(); release(); await run;
    assert.deepEqual(calls, [0]); assert.equal(queue.completed.size, 0); assert.equal(queue.error, "");
  });
  await test("wrong receipt sequence fails before any later request", async () => {
    const calls = [];
    global.fetch = async url => {
      if (url.includes("/transcripts?")) return Response.json(progress());
      calls.push(0); return Response.json(receipt(1));
    };
    const queue = new Queue(config, record, "en", () => {}); await queue.run();
    assert.deepEqual(calls, [0]); assert.equal(queue.completed.size, 0); assert.match(queue.error, /顺序/);
  });
  await test("original record snapshot is isolated from workspace changes", async () => {
    const copy = structuredClone(record), queue = new Queue(config, copy, "en", () => {});
    copy.chunks[0].sha256 = "c".repeat(64);
    assert.equal(queue.record.chunks[0].sha256, sha);
  });
  console.log(`${passed} classroom transcript checks passed`);
})().catch(error => { console.error(error); process.exitCode = 1; });

"use strict";
const assert = require("node:assert/strict"), client = require("../../src/lecture_copilot/web/classroom-summary-client.js");
const sha = "a".repeat(64), digest = "b".repeat(64), id = "3eebc413-c5e8-4f84-8c47-2d46ac8a71e3";
const record = {capture_id: id, state: "completed", chunk_count: 5,
  chunks: Array.from({length: 5}, (_, sequence) => ({sequence, start_sample: sequence * 480000, sample_count: 480000, size_bytes: 960044, sha256: sha}))};
const config = {captures_url: "/api/v1/captures", summary_timeout_seconds: 90};
function receipt(sequence, text = " original ") {
  return {capture_id: id, sequence, requested_language: "en", result_sha256: digest, start_sample: sequence * 480000, sample_count: 480000,
    result: {source: {sha256: sha, size_bytes: 960044, filename: `classroom-${id}-${String(sequence).padStart(3, "0")}.wav`},
      engine: "fixture", model_name: "fixture", language: "en", course: null, corrected_text: null, timestamp_recovery: null,
      sample_rate: 16000, channels: 1, duration_seconds: 30, inference_seconds: 0, raw_text: text,
      segments: [{start_seconds: 0, end_seconds: 2, text}]}};
}
function saved(end, text = " original ") {
  const receipts = Array.from({length: end - Math.floor(end / 4) * 4 + 1}, (_, i) => receipt(Math.floor(end / 4) * 4 + i, text));
  const segments = receipts.map(r => ({id: `${r.sequence}:0`, sequence: r.sequence, segment_index: 0,
    start_seconds: 0, end_seconds: 2, text}));
  return {capture_id: id, end_sequence: end, requested_language: "en", summary_sha256: digest,
    source: {policy: "cited-window-v1", capture_id: id, requested_language: "en", end_sequence: end,
      sources: receipts.map(r => ({sequence: r.sequence, transcript_sha256: digest, audio_sha256: sha,
        start_sample: r.start_sample, sample_count: r.sample_count, detected_language: "en", timestamp_recovery: false})), segments},
    output: {input_sha256: sha, request_sha256: sha, engine: "fixture", model_name: "fixture", inference_seconds: 0,
      draft: {points: [{text: "归纳结果", citations: [segments[0].id]}]}}};
}
function progress(completed = []) {
  return {capture_id: id, language: "en", chunk_count: 5, window_chunks: 4,
    entries: [3, 4].map(end_sequence => ({end_sequence, state: completed.includes(end_sequence) ? "completed" : "pending",
      input_sha256: sha, summary_sha256: completed.includes(end_sequence) ? digest : null}))};
}
let passed = 0;
async function test(name, fn) { await fn(); passed++; console.log(name); }
(async () => {
  await test("uncited evidence remains ordered, literal and separate from model output", () => {
    const doc = {createElement(tag) { return {tag, children: [], textContent: "", append(...items) { this.children.push(...items); }}; }};
    const parent = {ownerDocument: doc, children: [], append(...items) { this.children.push(...items); }};
    const value = saved(3), before = JSON.stringify(value);
    value.source.segments[1].text = "<img src=x onerror=alert(1)>";
    const original = JSON.stringify(value);
    client.appendEvidenceReview(parent, value);
    assert.equal(parent.children.length, 2);
    const details = parent.children[1];
    assert.match(details.children[0].textContent, /3 条/);
    assert.equal(details.children[2].textContent, "1:0: <img src=x onerror=alert(1)>");
    assert.equal(details.children[4].textContent, "3:0:  original ");
    assert.equal(JSON.stringify(value), original);
    const all = JSON.parse(before); all.output.draft.points[0].citations = all.source.segments.map(s => s.id);
    parent.children = []; client.appendEvidenceReview(parent, all); assert.equal(parent.children.length, 1);
  });

  await test("fixed windows include a short tail and indexes reject source and order mismatches", () => {
    assert.deepEqual(client.ends(5), [3, 4]); assert.deepEqual(client.ends(0), []);
    assert.equal(client.index(record, "en", progress()).entries.length, 2);
    for (const mutate of [v => {v.capture_id = "wrong";}, v => {v.window_chunks = 3;}, v => {v.entries[0].end_sequence = 0;},
      v => {v.entries[0].input_sha256 = "invalid";}, v => {v.entries[0].state = "invented";}]) {
      const value = progress(); mutate(value); assert.throws(() => client.index(record, "en", value));
    }
  });
  await test("quotes must match independent native receipts exactly and preserve BOM content", () => {
    const value = saved(4); assert.equal(client.verify(record, "en", value, [receipt(4)]), value);
    assert.equal(client.verify(record, "en", saved(4, "\ufeff"), [receipt(4, "\ufeff")]).source.segments[0].text, "\ufeff");
    assert.throws(() => client.verify(record, "en", value, [receipt(4, "invention")]));
    for (const mutate of [v => {v.source.sources[0].transcript_sha256 = sha;}, v => {v.source.segments[0].end_seconds = 3;},
      v => {v.output.draft.points[0].citations = ["4:99"];}, v => {v.output.draft.points[0].citations.push("4:0");}]) {
      const changed = saved(4); mutate(changed); assert.throws(() => client.verify(record, "en", changed, [receipt(4)]));
    }
  });
  await test("queue skips committed windows, processes pending serially and verifies raw references", async () => {
    const posts = [], reads = [];
    global.fetch = async (url, options) => {
      if (url.includes("/summaries?")) return Response.json(progress([3]));
      if (url.includes("/chunks/")) { reads.push(url); return Response.json(receipt(4)); }
      assert.equal(options.redirect, "error"); assert.equal(options.cache, "no-store");
      posts.push(url); return Response.json(saved(4));
    };
    const queue = new client.Queue(config, record, "en", () => {}); await queue.run();
    assert.equal(queue.completed, 2); assert.equal(posts.length, 1); assert.match(posts[0], /summaries\/4$/); assert.equal(reads.length, 1);
  });
  await test("failure preserves prefix and prevents later requests", async () => {
    const posts = [];
    global.fetch = async (url, options) => {
      if (url.includes("/summaries?")) return Response.json(progress());
      posts.push(url); assert.equal(options.method, "POST"); return Response.json({}, {status: 502});
    };
    const queue = new client.Queue(config, record, "en", () => {}); await queue.run();
    assert.equal(posts.length, 1); assert.equal(queue.completed, 0); assert.match(queue.error, /输出核查失败.*原文保留/);
  });
  await test("cancelled late result cannot advance or start another window", async () => {
    let release, began; const ready = new Promise(resolve => { began = resolve; }), posts = [];
    global.fetch = async url => {
      if (url.includes("/summaries?")) return Response.json(progress());
      posts.push(url); began(); await new Promise(resolve => { release = resolve; }); return Response.json(saved(3));
    };
    const queue = new client.Queue(config, record, "en", () => {}), run = queue.run(); await ready;
    queue.cancel(); release(); await run; assert.equal(posts.length, 1); assert.equal(queue.completed, 0);
  });
  await test("oversized bodies and bad content types are rejected", async () => {
    global.fetch = async () => new Response("x".repeat(1025), {headers: {"Content-Type": "application/json"}});
    await assert.rejects(client.request(config, record, "/summaries", {}, new AbortController().signal, 1024), /读取限制/);
    global.fetch = async () => new Response("{}", {headers: {"Content-Type": "text/html"}});
    await assert.rejects(client.request(config, record, "/summaries", {}, new AbortController().signal), /格式无效/);
  });
  console.log(`${passed} classroom summary checks passed`);
})().catch(error => { console.error(error); process.exitCode = 1; });

"use strict";
const assert = require("node:assert/strict");
const {build} = require("../../src/lecture_copilot/web/classroom-subtitles.js");
const record = {capture_id: "fixture", state: "interrupted", chunk_count: 3,
  chunks: Array.from({length: 3}, (_, sequence) => ({sequence, start_sample: sequence * 480000, sample_count: 480000, size_bytes: 960044, sha256: "a".repeat(64)}))};
function receipt(sequence, segments) {
  const chunk = record.chunks[sequence];
  return {capture_id: record.capture_id, sequence, requested_language: "en", start_sample: chunk.start_sample, sample_count: chunk.sample_count, result_sha256: "b".repeat(64),
    result: {source: {filename: `classroom-fixture-${String(sequence).padStart(3, "0")}.wav`, sha256: chunk.sha256, size_bytes: chunk.size_bytes},
      course: null, corrected_text: null, sample_rate: 16000, channels: 1, duration_seconds: chunk.sample_count / 16000, inference_seconds: 0,
      engine: "synthetic", model_name: "synthetic", language: "en", segments, raw_text: segments.map(x => x.text).join("")}};
}
const segment = (start_seconds, end_seconds, text) => ({start_seconds, end_seconds, text});
function payload() {return {schema_version: "1", kind: "classroom_raw_transcripts", time_basis: "sample_offset_seconds", sample_rate: 16000, capture: record, requested_language: "en",
  transcripts: [null, receipt(1, [segment(0, 0, " 原文\n<script> & -->\u0000 "), segment(0.0005, 0.0012, "overlap"), segment(1, 1.1, " "), segment(29.999, 30.5, "clamp"), segment(30.1, 30.2, "outside")]), receipt(2, [])], missing_sequences: [0], completed_count: 2, complete: false};}
const source = payload(), original = JSON.stringify(source), output = build(record, "en", source), bundle = JSON.parse(output.json);
assert.equal(JSON.stringify(source), original);
assert.equal(output.cue_count, 3); assert.equal(output.omitted_count, 2); assert.equal(output.missing_count, 1);
assert.deepEqual(bundle.empty_sequences, [2]); assert.deepEqual(bundle.source, source);
assert.match(output.srt, /^1\n00:00:30,000 --> 00:00:30,001\n原文 &lt;script&gt; &amp; --&gt;\n\n2\n00:00:30,000 --> 00:00:30,002/);
assert.match(output.vtt, /^WEBVTT\n\n1\n00:00:30.000 --> 00:00:30.001/);
assert.equal(bundle.audit[0].timing_adjusted, true);
assert.equal(bundle.audit[2].reason, "blank_text"); assert.equal(bundle.audit[4].reason, "outside_representable_audio");
assert.equal(bundle.audit[3].end_ms, 60000);
assert.equal(bundle.cues[1].start_ms, 30000); // overlapping cues stay separate
for (const mutate of [x => {x.transcripts[1].result.source.sha256 = "c".repeat(64);}, x => {x.transcripts[1].result.raw_text = "invention";}, x => {x.complete = true;}, x => {x.requested_language = "zh";}, x => {x.transcripts[2].sequence = 1;}]) {
  const value = payload(); mutate(value); assert.throws(() => build(record, "en", value));
}
const open = structuredClone(source); open.capture = {...record, state: "open"}; assert.throws(() => build(open.capture, "en", open));
const empty = {...source, transcripts: [null, receipt(1, []), receipt(2, [])]};
assert.equal(build(record, "en", empty).srt, ""); assert.equal(build(record, "en", empty).vtt, "WEBVTT\n\n");
// Sub-millisecond audio bounds admit no invented millisecond of speech.
const tinyRecord = {...record, chunks: record.chunks.map(x => ({...x}))}; tinyRecord.chunks[1].sample_count = 1;
const tiny = payload(); tiny.capture = tinyRecord; tiny.transcripts[1].sample_count = 1; tiny.transcripts[1].result.duration_seconds = 1 / 16000;
tiny.transcripts[1].result.segments = [segment(0, 0, "tiny")]; tiny.transcripts[1].result.raw_text = "tiny";
assert.equal(build(tinyRecord, "en", tiny).cue_count, 0);
const manyRecord = {...record, chunk_count: 5, chunks: Array.from({length: 5}, (_, sequence) => ({...record.chunks[0], sequence, start_sample: sequence * 480000}))};
const many = {...source, capture: manyRecord, transcripts: Array.from({length: 5}, (_, sequence) => {
  const x = receipt(0, Array.from({length: 5000}, () => segment(0, 0, "x"))); x.sequence = sequence; x.start_sample = sequence * 480000;
  x.result.source.filename = `classroom-fixture-${String(sequence).padStart(3, "0")}.wav`; return x;
}), missing_sequences: [], completed_count: 5, complete: true};
assert.throws(() => build(manyRecord, "en", many), /20000/);
console.log("source-bound subtitle encoding, overlaps, missing/empty, hostile text, rounding/clamping, empty/tiny audio and segment limits passed");

const large = structuredClone(many);
large.transcripts = large.transcripts.map(x => {x.result.segments = Array.from({length: 20}, () => segment(0, 1, "&".repeat(10000))); x.result.raw_text = x.result.segments.map(s => s.text).join(""); return x;});
assert.throws(() => build(manyRecord, "en", large), /8 MiB/);

'use strict';
const assert = require('node:assert/strict');
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
global.window = global;
global.LectureClassroomTranscriptClient = require('../../src/lecture_copilot/web/classroom-transcript-client.js');
require('../../src/lecture_copilot/web/notes-client.js');
const client = require('../../src/lecture_copilot/web/classroom-notes-client.js');
const {record, raws, notes, index} = data, signal = new AbortController().signal;
const clone = structuredClone;
(async () => {
  client.index(record, 'en', index);
  for (let i = 0; i < notes.length; i++) await client.validate(record, 'en', index.entries[i], notes[i], raws[i], signal);
  await client.validateExport(record, 'en', data.export, signal);
  for (const change of [x => {x.result.highlights[0].text = 'invented';}, x => {x.result.request_id = notes[1].result.request_id;},
    x => {x.source_transcript_sha256 = 'a'.repeat(64);}, x => {x.result.highlights[0].start_seconds += 1;},
    x => {x.requested_language = 'zh';}, x => {x.result.warnings = [];}, x => {x.result.highlights.push(x.result.highlights[0]);}]) {
    const bad = clone(notes[0]); change(bad);
    await assert.rejects(client.validate(record, 'en', index.entries[0], bad, raws[0], signal));
  }
  for (const change of [x => {x.entries[0].classroom_highlights[0].start_seconds += 10;},
    x => {x.counts.completed++;}, x => {x.entries.reverse();}, x => {x.entries[0].state = 'pending';}]) {
    const bad = clone(data.export); change(bad);
    await assert.rejects(client.validateExport(record, 'en', bad, signal));
  }
  const bad = clone(index); bad.entries.reverse(); assert.throws(() => client.index(record, 'en', bad));
  const pending = clone(index); pending.entries[1].state = 'pending'; pending.entries[1].notes_sha256 = null;
  const calls = [];
  global.fetch = async (url, options) => {
    if (url.includes('/notes?')) return Response.json(pending);
    if (url.includes('/transcript?')) return Response.json(raws[1]);
    calls.push(url); assert.equal(JSON.parse(options.body).source_transcript_sha256, raws[1].result_sha256);
    return Response.json(notes[1]);
  };
  let queue = new client.Queue({captures_url:'/captures'}, record, 'en', () => {});
  await queue.run(); assert.equal(queue.error, ''); assert.equal(calls.length, 1); assert.equal(queue.entries[1].state, 'completed');
  let release, began; const ready = new Promise(resolve => {began = resolve;});
  global.fetch = async url => {
    if (url.includes('/notes?')) return Response.json(pending);
    if (url.includes('/transcript?')) return Response.json(raws[1]);
    began(); await new Promise(resolve => {release = resolve;}); return Response.json(notes[1]);
  };
  queue = new client.Queue({captures_url:'/captures'}, record, 'en', () => {});
  const run = queue.run(); await ready; queue.cancel(); release(); await run;
  assert.equal(queue.entries[1].state, 'pending'); assert.equal(queue.active, false);
  const aborted = new AbortController(); aborted.abort();
  await assert.rejects(client.validate(record, 'en', index.entries[0], notes[0], raws[0], aborted.signal));
  console.log('backend/browser excerpts, tampering, Unicode, resume and cancellation passed');
})().catch(error => {console.error(error); process.exitCode = 1;});

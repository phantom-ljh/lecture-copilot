'use strict';
const assert = require('node:assert/strict');
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const client = require('../../src/lecture_copilot/web/classroom-bilingual-search-client.js');
const signal = new AbortController().signal;
global.location = {href:'http://localhost/', origin:'http://localhost'};
(async () => {
  for (const page of data.pages) await client.validate(data.record, page.request, page, signal);
  const first = data.pages[0];
  for (const mutate of [x => {x.hits[0].text = 'invented';}, x => {x.hits[0].start_seconds = .01;},
    x => {x.hits[0].end_seconds = .09;}, x => {x.hits[0].sequence = 2;}, x => {x.hits.reverse();},
    x => {x.total_hits++;}, x => {x.sources[0].result.source.sha256 = 'f'.repeat(64);},
    x => {x.sources[0].result.raw_text = 'unrelated';}, x => {x.translations = [];},
    x => {x.translations[0].result.source_sha256 = 'f'.repeat(64);},
    x => {x.translations[0].source_transcript_sha256 = 'f'.repeat(64);},
    x => {x.translations[0].translation_sha256 = 'f'.repeat(64);},
    x => {x.coverage[0].state = 'pending';}, x => {x.snapshot_sha256 = 'f'.repeat(64);},
    x => {x.request.query = 'unrelated';}, x => {x.hits[0].timestamp_recovery = true;},
    x => {x.hits[0].requires_numeric_review = false;}, x => {x.hits[0].crosses_requested_boundary = true;},
    x => {x.coverage.reverse();}, x => {x.alignment = 'sentence';}]) {
    const bad = structuredClone(first); mutate(bad);
    await assert.rejects(client.validate(data.record, first.request, bad, signal));
  }
  const aborted = new AbortController(); aborted.abort();
  await assert.rejects(client.validate(data.record, first.request, first, aborted.signal));
  global.fetch = async (url, options) => {
    assert.match(url, /\/translations\/search$/); assert.equal(options.cache, 'no-store');
    return Response.json(first);
  };
  assert.deepEqual(await client.search({captures_url:'/captures'}, data.record, first.request, signal), first);
  for (const response of [Response.json(first, {headers:{'Content-Length':'8388609'}}),
    Response.json(first, {headers:{'Content-Length':'1'}}), new Response('x'), Response.json({}, {status:409})]) {
    global.fetch = async () => response;
    await assert.rejects(client.search({captures_url:'/captures'}, data.record, first.request, signal));
  }
})().catch(error => {console.error(error); process.exitCode = 1;});

'use strict';
const assert = require('node:assert/strict');
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const client = require('../../src/lecture_copilot/web/classroom-overview-client.js');
const signal = new AbortController().signal;
global.location = {href:'http://localhost/', origin:'http://localhost'};
(async () => {
  for (const page of data.pages) await client.validate(data.record, page.request, page, signal);
  const first = data.pages[0];
  for (const mutate of [x => {x.hits[0].text = 'invented';}, x => {x.hits[0].start_seconds = 10;},
    x => {x.hits[0].segment_index = 2;}, x => {x.hits.reverse();}, x => {x.eligible_segment_count++;},
    x => {x.omitted_segment_count++;}, x => {x.sources = [];}, x => {x.snapshot_sha256 = 'f'.repeat(64);},
    x => {x.request.max_highlights = 1;}, x => {x.method = 'generated';},
    x => {x.hits[0].timestamp_recovery = true;}, x => {x.coverage.reverse();}]) {
    const bad = structuredClone(first); mutate(bad);
    await assert.rejects(client.validate(data.record, first.request, bad, signal));
  }
  for (const maximum of [0, 25, true]) {
    const bad = structuredClone(first); bad.request.max_highlights = maximum;
    await assert.rejects(client.validate(data.record, bad.request, bad, signal));
  }
  const aborted = new AbortController(); aborted.abort();
  await assert.rejects(client.validate(data.record, first.request, first, aborted.signal));
  global.fetch = async (url, options) => {assert.match(url, /\/overview$/); return Response.json(first);};
  assert.deepEqual(await client.overview({captures_url:'/captures'}, data.record, first.request, signal), first);
})().catch(error => {console.error(error); process.exitCode = 1;});

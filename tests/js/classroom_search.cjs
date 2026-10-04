'use strict';
const assert = require('node:assert/strict');
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const client = require('../../src/lecture_copilot/web/classroom-search-client.js');
const signal = new AbortController().signal;
global.location = {href:'http://localhost/', origin:'http://localhost'};
(async () => {
  for (const page of data.pages) await client.validate(data.record, page.request, page, signal);
  const first = data.pages[0];
  for (const mutate of [x => {x.hits[0].text = 'invented';}, x => {x.hits[0].start_seconds = 10;},
    x => {x.hits[0].segment_index = 2;}, x => {x.hits.reverse();}, x => {x.total_hits++;},
    x => {x.sources[0].result.source.sha256 = 'f'.repeat(64);}, x => {x.sources = [];},
    x => {x.snapshot_sha256 = 'f'.repeat(64);}, x => {x.coverage[2].state = 'empty';},
    x => {x.request.query = 'unrelated';}, x => {x.hits[0].timestamp_recovery = true;},
    x => {x.hits[0].crosses_requested_boundary = true;}, x => {x.coverage.reverse();}]) {
    const bad = structuredClone(first); mutate(bad);
    await assert.rejects(client.validate(data.record, first.request, bad, signal));
  }
  assert.equal(client.clean('\u0085 中文 \u00a0'), '中文');
  assert.equal(client.clean('\ufeff'), '\ufeff');
  assert.equal(client.key('ABC İß'), 'abc İß');
  const aborted = new AbortController(); aborted.abort();
  await assert.rejects(client.validate(data.record, first.request, first, aborted.signal));
  global.fetch = async (_, options) => {
    assert.equal(options.cache, 'no-store'); assert.equal(options.redirect, 'error');
    return Response.json(first);
  };
  assert.deepEqual(await client.search({captures_url:'/captures'}, data.record, first.request, signal), first);
  for (const response of [Response.json(first, {headers:{'Content-Length':'8388609'}}),
    Response.json(first, {headers:{'Content-Length':'1'}}), new Response('x'),
    Response.json({}, {status:409})]) {
    global.fetch = async () => response;
    await assert.rejects(client.search({captures_url:'/captures'}, data.record, first.request, signal));
  }
  let cancelled = false;
  global.fetch = async () => new Response(new ReadableStream({
    start(controller) {controller.enqueue(new Uint8Array(8388609));},
    cancel() {cancelled = true;}
  }), {headers:{'Content-Type':'application/json'}});
  await assert.rejects(client.search({captures_url:'/captures'}, data.record, first.request, signal));
  assert.equal(cancelled, true);
})().catch(error => {console.error(error); process.exitCode = 1;});

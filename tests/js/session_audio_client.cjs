'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {validate, download} = require('../../src/lecture_copilot/web/session-audio-client.js');
const source = {filename: 'original.wav', size_bytes: 4, sha256: 'a'.repeat(64)};
const record = {session_id: 'fixture-id', bundle: {source_transcript: {source}}};
const info = {session_id: record.session_id, source, stored: true, media_type: 'audio/wav'};
const config = {sessions_url: '/api/v1/sessions'};

for (const [name, change] of Object.entries({
  id: {session_id: 'other'}, hash: {source: {...source, sha256: 'b'.repeat(64)}},
  size: {source: {...source, size_bytes: 5}}, filename: {source: {...source, filename: 'other.wav'}},
  media: {media_type: 'text/html'}, flag: {stored: 1}, absent: {stored: false}
})) test(`rejects inconsistent ${name} metadata`, () => {
  assert.throws(() => validate({...info, ...change}, record));
});

test('accepts explicit attachment absence', () => {
  assert.equal(validate({...info, stored: false, media_type: null}, record).stored, false);
});

function mockResponse(chunks, headers = {'Content-Type': 'audio/wav'}, callback) {
  let index = 0, cancelled = false;
  const body = new ReadableStream({
    pull(controller) {
      if (index < chunks.length) {
        if (callback) callback(index);
        controller.enqueue(new Uint8Array(chunks[index++]));
      } else controller.close();
    },
    cancel() { cancelled = true; }
  });
  return {response: new Response(body, {headers}), cancelled: () => cancelled};
}

test('reads exact original byte budget with no cache and redirects disabled', async () => {
  const mock = mockResponse([[1,2],[3,4]], {'Content-Type':'audio/wav', 'Content-Length':'4'});
  const original = global.fetch;
  global.fetch = async (url, options) => {
    assert.equal(url, '/api/v1/sessions/fixture-id/audio');
    assert.equal(options.redirect, 'error'); assert.equal(options.cache, 'no-store');
    return mock.response;
  };
  try {
    const result = await download(config, record, info, new AbortController().signal);
    assert.equal(result.type, 'audio/wav');
    assert.deepEqual(Array.from(new Uint8Array(await result.arrayBuffer())), [1,2,3,4]);
  } finally { global.fetch = original; }
});

for (const [name, chunks, headers] of [
  ['oversize', [[1,2,3],[4,5]], {'Content-Type':'audio/wav'}],
  ['truncated', [[1,2,3]], {'Content-Type':'audio/wav'}],
  ['wrong length', [[1,2,3,4]], {'Content-Type':'audio/wav', 'Content-Length':'99'}],
  ['wrong media', [[1,2,3,4]], {'Content-Type':'text/html'}]
]) test(`rejects ${name} byte response`, async () => {
  const mock = mockResponse(chunks, headers);
  const original = global.fetch; global.fetch = async () => mock.response;
  try { await assert.rejects(download(config, record, info, new AbortController().signal)); }
  finally { global.fetch = original; }
});

test('cancels an over-budget stream before consuming all chunks', async () => {
  const mock = mockResponse([[1,2,3,4,5], [6], [7], [8]]);
  const original = global.fetch; global.fetch = async () => mock.response;
  try {
    await assert.rejects(download(config, record, info, new AbortController().signal));
    assert.equal(mock.cancelled(), true);
  } finally { global.fetch = original; }
});

test('ignores a response returned after cancellation', async () => {
  const owner = new AbortController(), mock = mockResponse([[1,2,3,4],[5]]);
  const original = global.fetch; global.fetch = async () => { owner.abort(); return mock.response; };
  try {
    await assert.rejects(download(config, record, info, owner.signal), {name:'AbortError'});
    assert.equal(mock.cancelled(), true);
  } finally { global.fetch = original; }
});

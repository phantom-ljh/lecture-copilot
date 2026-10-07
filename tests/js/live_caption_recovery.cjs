const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
const {test} = require('node:test'), assert = require('node:assert/strict');
const web = path.join(__dirname, '../../src/lecture_copilot/web');
const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture() {
  let now = 0;
  const requests = [], statuses = [], previews = [], finals = [], timers = [];
  class Clock extends Date {static now() {return now;} constructor(...args) {super(...(args.length ? args : [now]));}}
  const scope = {window: {}, Int16Array, Number, DataView, ArrayBuffer, Blob, FormData,
    AbortController, DOMException, TypeError, Date: Clock,
    setTimeout(cb) {const t = {cb}; timers.push(t); return t;}, clearTimeout(t) {t.cleared = true;},
    clearInterval() {}, fetch: (url, options) => new Promise((resolve, reject) => requests.push({options, resolve, reject}))};
  for (const name of ['pcm-window.js', 'live-captions.js']) vm.runInNewContext(fs.readFileSync(path.join(web, name), 'utf8'), scope);
  const live = new scope.window.LectureLiveCaptions({url:'/transcribe', timeout:10, language:'en',
    onStatus(text){statuses.push(text);}, onBusy(){}, onPreview(result, revision){previews.push(revision);},
    onFinal(result){finals.push(result);}});
  return {live, requests, statuses, previews, finals, timers,
    feed(seconds) {live.window.append(new Int16Array(seconds * 16000));},
    advance(seconds) {now += seconds * 1000;},
    async fail(i, status) {requests[i].resolve({ok:false, status}); await flush();},
    async ok(i) {requests[i].resolve({ok:true, status:200, json:async()=>({raw_text:'original raw', duration_seconds:4})}); await flush();}};
}
test('two cooldowns require fresh audio; third consecutive failure pauses; final still works', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); await f.fail(0, 502);
  assert.equal(f.live.capturing, true); assert.equal(f.live.history.failures[0].recovery, 'next-fresh-window');
  assert.equal(f.live.history.failures[0].retry_after_seconds, 4);
  f.feed(4); f.advance(3); f.live.preview(); assert.equal(f.requests.length, 1);
  f.advance(1); f.live.preview(); assert.equal(f.requests.length, 2);
  await f.fail(1, 504); assert.equal(f.live.history.failures[1].retry_after_seconds, 8);
  f.feed(4); f.advance(7); f.live.preview(); assert.equal(f.requests.length, 2);
  f.advance(1); f.live.preview(); await f.fail(2, 502);
  assert.equal(f.requests.length, 3); assert.equal(f.live.capturing, false);
  assert.equal(f.live.history.failures[2].recovery, 'paused');
  assert.equal(f.live.history.revisions.length, 0); assert.equal(f.previews.length, 0);
  assert.match(f.statuses.at(-1), /预览已暂停/);
  f.live.finish(new Blob(['full original']), 'full.webm'); assert.equal(f.requests.length, 4);
  assert.equal(await f.requests[3].options.body.get('file').text(), 'full original');
  await f.ok(3); assert.equal(f.finals.length, 1); assert.equal(f.live.active, false);
});
test('successful recovery resets streak, records exact range and does not resubmit failed audio', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); await f.fail(0, 502);
  f.advance(4); f.live.preview(); assert.equal(f.requests.length, 1); // No new audio, no retry.
  f.feed(4); f.live.preview(); await f.ok(1);
  assert.equal(f.live.consecutiveFailures, 0); assert.equal(f.live.retryAfter, 0);
  assert.equal(f.previews[0].window.end_seconds, 8); assert.equal(f.previews[0].result.raw_text, 'original raw');
  assert.equal(f.live.history.failures[0].window.end_seconds, 4);
  f.feed(4); f.live.preview(); await f.fail(2, 504);
  assert.equal(f.live.consecutiveFailures, 1); assert.equal(f.live.history.failures[1].retry_after_seconds, 4);
  f.live.cancel();
});
test('slow failed request recovers latest window and preserves preview coverage gap', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); f.feed(24); f.advance(24);
  await f.fail(0, 502); f.feed(4); f.advance(4); f.live.preview(); await f.ok(1);
  assert.equal(f.previews[0].window.start_seconds, 20); assert.equal(f.previews[0].window.end_seconds, 32);
  assert.equal(f.previews[0].gap_before.start_seconds, 0); assert.equal(f.previews[0].gap_before.end_seconds, 20);
  assert.equal(f.requests[1].options.body.get('file').size, 384044);
  f.live.cancel();
});
for (const status of [409, 422, 503, 500]) test(`HTTP ${status} is not retried automatically`, async () => {
  const f = fixture(); f.feed(4); f.live.preview(); await f.fail(0, status);
  f.advance(60); f.live.preview(); assert.equal(f.requests.length, 1); assert.equal(f.live.capturing, false);
  assert.equal(f.live.history.failures[0].recovery, 'paused'); f.live.cancel();
});
test('network failure, malformed response and local deadline never resubmit uncertain server work', async () => {
  for (const mode of ['network', 'malformed', 'deadline']) {
    const f = fixture(); f.feed(4); f.live.preview();
    if (mode === 'network') f.requests[0].reject(new TypeError('disconnected'));
    if (mode === 'malformed') f.requests[0].resolve({ok:true, status:200, json:async()=>{throw new Error('invalid JSON');}});
    if (mode === 'deadline') {f.timers[0].cb(); f.requests[0].resolve({ok:true, status:200, json:async()=>({raw_text:'late'})});}
    await flush(); f.advance(30); f.live.preview();
    assert.equal(f.requests.length, 1); assert.equal(f.live.capturing, false); assert.equal(f.previews.length, 0);
    assert.equal(f.live.history.failures[0].recovery, 'paused'); f.live.cancel();
  }
});
test('stop during cooldown gives final priority without waiting or another preview', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); await f.fail(0, 502);
  f.feed(4); f.live.finish(new Blob(['complete']), 'complete.webm'); assert.equal(f.requests.length, 2);
  assert.equal(f.requests[1].options.body.get('file').name, 'complete.webm');
  await f.ok(1); f.advance(60); f.live.preview(); assert.equal(f.requests.length, 2);
});
test('stop during a failed preview gives final the next slot and preserves failure evidence', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); f.live.finish(new Blob(['complete']), 'complete.webm');
  await f.fail(0, 502); assert.equal(f.requests.length, 2);
  assert.equal(f.live.history.failures[0].recovery, 'final-pending'); await f.ok(1);
  assert.equal(f.finals.length, 1); assert.equal(f.previews.length, 0);
});
test('cancel during cooldown or in flight prevents a late retry or history mutation', async () => {
  const f = fixture(); f.feed(4); f.live.preview(); await f.fail(0, 502); f.feed(4); f.live.cancel();
  f.advance(60); f.live.preview(); assert.equal(f.requests.length, 1); assert.equal(f.live.history.failures.length, 1);
  const g = fixture(); g.feed(4); g.live.preview(); g.live.cancel(); await g.fail(0, 502);
  assert.equal(g.live.history.failures.length, 0); assert.equal(g.requests.length, 1);
});
test('attempt budget includes failed requests and reserves a final slot', async () => {
  const f = fixture(); f.live.previewAttempts = 78; f.feed(4); f.live.preview(); await f.fail(0, 502);
  assert.equal(f.live.previewAttempts, 79); assert.equal(f.live.capturing, false);
  f.live.finish(new Blob(['complete']), 'complete.webm'); await f.ok(1); assert.equal(f.finals.length, 1);
});

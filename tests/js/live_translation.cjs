const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
const {test} = require('node:test'), assert = require('node:assert/strict');
const web = path.join(__dirname, '../../src/lecture_copilot/web');
const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture() {
  const timers = [], requests = [], shown = [], statuses = [];
  const scope = {window: {}, structuredClone, AbortController, DOMException, Date, Number,
    setTimeout(cb) {const timer = {cb}; timers.push(timer); return timer;}, clearTimeout(t) {t.cleared = true;}};
  vm.runInNewContext(fs.readFileSync(path.join(web, 'live-translation.js'), 'utf8'), scope);
  const live = new scope.window.LectureLiveTranslation({timeout: 60,
    translate(text, signal) {return new Promise((resolve, reject) => requests.push({text, signal, resolve, reject}));},
    onResult(result, revision) {shown.push({result, revision});}, onClear() {shown.length = 0;},
    onStatus(message) {statuses.push(message);}, onState() {},
  });
  return {live, timers, requests, shown, statuses};
}
function revision(sequence, text = `source ${sequence}`, kind = 'preview', language = 'en') {
  return {sequence, kind, window: kind === 'final' ? null : {start_seconds: 0, end_seconds: 8},
    result: {raw_text: text, language, corrected_text: null, source: {sha256: 'a'.repeat(64)}}};
}
test('one in flight; replace pending sources; display completed bound sources while newer work waits', async () => {
  const {live, requests, shown} = fixture();
  live.offer(revision(1)); live.offer(revision(2)); live.offer(revision(3));
  assert.equal(requests.length, 1); assert.equal(live.history.entries[1].reason, 'superseded');
  requests[0].resolve({source_text: 'source 1', translated_text: '旧'}); await flush();
  assert.equal(shown[0].revision.sequence, 1); assert.equal(requests.length, 2); assert.equal(requests[1].text, 'source 3');
  requests[1].resolve({source_text: 'source 3', translated_text: '新'}); await flush();
  assert.equal(shown.at(-1).revision.sequence, 3);
  assert.equal(live.history.entries[0].status, 'succeeded');
  assert.equal(live.history.entries[0].translation.translated_text, '旧');
  assert.equal(live.history.entries[2].status, 'succeeded');
});
test('new source retains paired Chinese while waiting; snapshots are independent', async () => {
  const {live, requests, shown} = fixture();
  live.offer(revision(1)); requests[0].resolve({translated_text: '一'}); await flush();
  assert.equal(shown.length, 1);
  live.offer(revision(2)); assert.equal(shown.length, 1);
  const pending = revision(3); live.offer(pending); pending.result.raw_text = 'mutated';
  requests[1].resolve({translated_text: '二'}); await flush();
  assert.equal(requests[2].text, 'source 3');
  requests[2].resolve({translated_text: '三'}); await flush();
});
test('stop discards preview queue, hides late preview, and gives final next slot', async () => {
  const {live, requests, shown} = fixture();
  live.offer(revision(1)); live.offer(revision(2)); live.finishPreviews();
  assert.equal(live.history.entries[1].reason, 'recording-ended');
  live.offer(revision(3, 'complete raw', 'final'));
  requests[0].resolve({translated_text: '旧'}); await flush();
  assert.equal(shown.length, 0); assert.equal(requests[1].text, 'complete raw');
  requests[1].resolve({translated_text: '完整'}); await flush();
  assert.equal(shown[0].revision.kind, 'final'); assert.equal(live.active, false);
  assert.equal(live.history.cancelled, false);
  assert.equal(live.history.entries[2].source_revision_sequence, 3);
});
test('cancellation aborts local waiting and cannot publish a late result or drain pending', async () => {
  const {live, requests, shown} = fixture();
  live.offer(revision(1)); live.offer(revision(2)); live.cancel();
  assert.equal(requests[0].signal.aborted, true);
  requests[0].resolve({translated_text: 'LATE'}); await flush();
  assert.equal(requests.length, 1); assert.equal(shown.length, 0);
  assert.equal(live.history.cancelled, true);
  assert.deepEqual(Array.from(live.history.entries, e => e.status), ['cancelled', 'cancelled']);
});
test('failure pauses auto translation, records skipped pending/final, and retains source evidence', async () => {
  const {live, requests, shown, statuses} = fixture();
  const raw = revision(1); live.offer(raw); live.offer(revision(2));
  requests[0].reject(new Error('provider unavailable')); await flush();
  assert.equal(live.paused, true); assert.equal(live.history.entries[0].status, 'failed');
  assert.equal(live.history.entries[1].reason, 'translation-paused');
  live.offer(revision(3, 'final', 'final')); assert.equal(requests.length, 1);
  assert.equal(live.history.entries[2].reason, 'paused'); assert.equal(shown.length, 0);
  assert.equal(raw.result.corrected_text, null); assert.match(statuses.at(-1), /暂停/);
});
test('client deadline rejects an ignored abort response and pauses without starting queued work', async () => {
  const {live, requests, timers, shown} = fixture();
  live.offer(revision(1)); live.offer(revision(2)); timers[0].cb();
  requests[0].resolve({translated_text: 'LATE timeout'}); await flush();
  assert.equal(shown.length, 0); assert.equal(live.history.entries[0].reason, 'timeout');
  assert.equal(live.paused, true); assert.equal(requests.length, 1); assert.equal(timers[0].cleared, true);
});
test('unsupported, empty and oversized sources are explicit skips without submission', () => {
  const {live, requests} = fixture();
  live.offer(revision(1, '中文', 'preview', 'zh')); live.offer(revision(2, ' \n '));
  live.offer(revision(3, 'a'.repeat(6001))); live.finishPreviews(); live.offer(revision(4));
  assert.equal(requests.length, 0);
  assert.deepEqual(Array.from(live.history.entries, e => e.reason),
    ['unsupported-language', 'empty-source', 'source-too-long', 'recording-ended']);
});
test('duplicate revisions do not submit twice; history budget stays bounded', () => {
  const {live, requests} = fixture();
  live.offer(revision(1, '')); live.offer(revision(1, 'duplicate'));
  for (let i = 2; i <= 90; i++) live.offer(revision(i, ''));
  assert.equal(live.history.entries.length, 80); assert.equal(requests.length, 0); assert.equal(live.paused, true);
});
function clientFixture(fetch) {
  const scope = {window: {}, location: {href: 'http://localhost/', origin: 'http://localhost'},
    URL, Number, DOMException, TextEncoder, Uint8Array, crypto: require('node:crypto').webcrypto, fetch};
  vm.runInNewContext(fs.readFileSync(path.join(web, 'translation-client.js'), 'utf8'), scope);
  return scope.window.LectureTranslationClient;
}
const config = {translate_url: '/api/v1/translation/translate', translation_timeout_seconds: 60};
function translated(text) {
  return {source_text: text, source_sha256: require('node:crypto').createHash('sha256').update(text).digest('hex'),
    source_language: 'en', target_language: 'zh-Hans', translated_text: '中文',
    chunks: [{source_text: text, translated_text: '中文'}]};
}
test('shared request preserves exact input and verifies response binding', async () => {
  const text = ' raw\n text ', data = translated(text); let input;
  const client = clientFixture(async (url, options) => {
    input = JSON.parse(options.body); return {ok: true, json: async () => data};
  });
  assert.equal(await client.request(config, text, new AbortController().signal), data);
  assert.equal(input.text, text); assert.equal(input.target_language, 'zh-Hans');
});
test('shared request rejects mismatched hash, languages, chunks and empty outputs', async () => {
  for (const change of [{source_sha256: '0'.repeat(64)}, {source_text: 'wrong'},
    {target_language: 'zh-Hant'}, {chunks: [null]}, {chunks: []},
    {chunks: [{source_text: 'raw', translated_text: ''}]}, {translated_text: ' '}]) {
    const client = clientFixture(async () => ({ok: true, json: async () => ({...translated('raw'), ...change})}));
    await assert.rejects(client.request(config, 'raw', new AbortController().signal), /校验失败/);
  }
});
test('shared request checks abort even if fetch ignores AbortSignal', async () => {
  const controller = new AbortController(); let release;
  const client = clientFixture(() => new Promise(resolve => {release = resolve;}));
  const promise = client.request(config, 'raw', controller.signal);
  controller.abort(); release({ok: true, json: async () => translated('raw')});
  await assert.rejects(promise, {name: 'AbortError'});
});
test('config disallows cross-origin requests and invalid timeout', async () => {
  const client = clientFixture(() => {throw new Error('must not fetch');});
  for (const change of [{translate_url: 'https://other.invalid/'},
    {translation_timeout_seconds: NaN}, {translation_timeout_seconds: 181}]) {
    await assert.rejects(client.request({...config, ...change}, 'raw', new AbortController().signal), /配置无效/);
  }
});

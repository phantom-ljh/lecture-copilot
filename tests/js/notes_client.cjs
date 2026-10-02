'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const crypto = require('node:crypto');
const source = {source: {filename: 'fixture.wav', size_bytes: 100, sha256: 'a'.repeat(64)},
  raw_text: ' Not $2,000. 中文 −2.5 eV.', language: 'en', duration_seconds: 8, course: null,
  segments: [{start_seconds: 0, end_seconds: 4, text: ' Not $2,000.'},
    {start_seconds: 4, end_seconds: 8, text: ' 中文 −2.5 eV.'}]};
const payload = {request_id: '12345678-1234-1234-1234-123456789abc', transcript: source,
  time_range: {start_seconds: 2, end_seconds: 6}, max_highlights: 2};
function valid() {
  return {schema_version: '1', method: 'time-buckets-lexical-v1', request_id: payload.request_id,
    source: {...source.source}, source_text_sha256: crypto.createHash('sha256').update(source.raw_text).digest('hex'),
    source_language: 'en', source_duration_seconds: 8, course: null, time_range: {...payload.time_range},
    eligible_segment_count: 2, omitted_segment_count: 0,
    highlights: source.segments.map((s, i) => ({...s, segment_index: i, crosses_requested_boundary: true})),
    warnings: ['asr_unverified', 'extractive_selection', 'range_boundary_segments']};
}
function client(data, callback, expectedSource = source) {
  const context = {window: {}, location: {href: 'http://localhost/', origin: 'http://localhost'},
    crypto: crypto.webcrypto, URL, TextEncoder, DOMException,
    fetch: async (_url, options) => {
      assert.equal(JSON.parse(options.body).transcript.raw_text, expectedSource.raw_text);
      return {ok: true, json: async () => { if (callback) callback(); return data; }};
    }};
  vm.runInNewContext(fs.readFileSync('src/lecture_copilot/web/notes-client.js', 'utf8'), context);
  return context.window.LectureNotesClient;
}
test('accepts exact source segments, Unicode, amounts and boundary disclosures', async () => {
  const data = valid();
  const actual = await client(data).request({notes_url: '/api/v1/notes/extract'}, payload, new AbortController().signal);
  assert.equal(actual, data);
  assert.equal(actual.highlights[0].text, ' Not $2,000.');
});
for (const [name, mutate] of Object.entries({
  invented: r => r.highlights[0].text = 'invented',
  timestamp: r => r.highlights[0].end_seconds = 3,
  index: r => r.highlights[0].segment_index = 9000,
  nullHighlight: r => r.highlights[0] = null,
  duplicate: r => r.highlights[1] = r.highlights[0],
  reversed: r => r.highlights.reverse(),
  source: r => r.source.sha256 = 'b'.repeat(64),
  textHash: r => r.source_text_sha256 = 'b'.repeat(64),
  request: r => r.request_id = 'different',
  range: r => r.time_range.end_seconds = 8,
  eligible: r => r.eligible_segment_count = 3,
  omitted: r => r.omitted_segment_count = 1,
  boundary: r => r.highlights[0].crosses_requested_boundary = false,
  missing: r => r.highlights = [],
  warning: r => r.warnings = [],
  method: r => r.method = 'invented-method',
  course: r => r.course = {course_version: 99},
})) test(`rejects ${name} corruption`, async () => {
  const data = valid(); mutate(data);
  await assert.rejects(client(data).request({notes_url: '/api/v1/notes/extract'}, payload, new AbortController().signal), /校验失败/);
});
test('rejects cross-origin configuration before fetching', async () => {
  await assert.rejects(client(valid()).request({notes_url: 'https://example.com/notes'}, payload, new AbortController().signal), /配置无效/);
});
test('ignores cancelled response even when fetch ignores abort', async () => {
  const owner = new AbortController();
  await assert.rejects(client(valid(), () => owner.abort()).request({notes_url: '/notes'}, payload, owner.signal), /Aborted/);
});
function linkedFixture() {
  const p = structuredClone(payload);
  const binding = {course_id:'12345678-1234-1234-1234-123456789abd',course_version:2,
    course_name:'Accounting',content_fingerprint:'a'.repeat(64)};
  p.transcript.course=binding;p.link_course=true;
  const r=valid();r.course=binding;
  r.course_links={method:'exact-label-v1',course:binding,
    sources:[{source:{id:'document',filename:'course.docx',sha256:'a'.repeat(64)}}],
    segments:[{segment_index:0,omitted_matches:0,matches:[{
      category:'glossary',item_index:0,status:'confirmed',label:'Not',value:'reviewed',
      original_label:'Not',original_value:'original',evidence:[{
        source_document_id:'document',start_char:0,end_char:7,quote:'Not: no',
        locator:{page_number:2,section_path:[]},additional_locators:[]
      }]
    }]},{segment_index:1,omitted_matches:0,matches:[]}]};
  return [p,r];
}
test('accepts explicitly requested source-bound course links',async()=>{
  const [p,r]=linkedFixture();assert.equal(await client(r).request({notes_url:'/notes'},p,new AbortController().signal),r);
});
for(const [name,mutate] of Object.entries({
  stale:r=>r.course_links.course={...r.course_links.course,course_version:99},
  unmatched:r=>r.course_links.segments[0].matches[0].label='taxation',
  candidate:r=>r.course_links.segments[0].matches[0].status='candidate',
  document:r=>r.course_links.sources=[],
  span:r=>r.course_links.segments[0].matches[0].evidence[0].end_char=99,
  index:r=>r.course_links.segments[0].segment_index=999,
}))test(`rejects corrupted course ${name}`,async()=>{
  const [p,r]=linkedFixture();mutate(r);
  await assert.rejects(client(r).request({notes_url:'/notes'},p,new AbortController().signal),/校验失败/);
});

for (const [index, [label, speech, expected]] of JSON.parse(fs.readFileSync('tests/fixtures/course_label_matches.json', 'utf8')).entries()) {
  test(`shared Unicode label fixture ${index}`, async () => {
    const [p, r] = linkedFixture();
    p.transcript.segments[0].text = r.highlights[0].text = speech;
    p.transcript.raw_text = p.transcript.segments.map(s => s.text).join('');
    r.source_text_sha256 = crypto.createHash('sha256').update(p.transcript.raw_text).digest('hex');
    r.course_links.segments[0].matches[0].label = label;
    const result = client(r, null, p.transcript).request({notes_url:'/notes'}, p, new AbortController().signal);
    if (expected) assert.equal(await result, r);
    else await assert.rejects(result, /校验失败/);
  });
}

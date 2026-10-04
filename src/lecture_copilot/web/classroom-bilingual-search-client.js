"use strict";
((root, factory) => {
  const local = typeof module === "object" && module.exports;
  const api = factory(local ? require("./classroom-search-client.js") : root.LectureClassroomSearchClient,
    local ? require("./classroom-translation-client.js") : root.LectureClassroomTranslationClient,
    local ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient);
  if (local) module.exports = api;
  else root.LectureClassroomBilingualSearchClient = api;
})(globalThis, (searchClient, translationClient, rawClient) => {
  const hash = text => typeof text === "string" && /^[0-9a-f]{64}$/.test(text);
  async function validate(record, request, page, signal) {
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    const actual = page?.request;
    if (page?.schema_version !== "1" || page.kind !== "classroom_translation_search"
      || page.matching !== "ascii-case-insensitive-literal-v1" || page.time_basis !== "sample_offset_seconds"
      || page.alignment !== "whole-audio-chunk-v1" || JSON.stringify(page.capture) !== JSON.stringify(record)
      || !hash(page.snapshot_sha256) || !actual || actual.language !== request.language
      || actual.query !== searchClient.clean(request.query) || actual.offset !== request.offset || actual.limit !== request.limit
      || JSON.stringify(actual.time_range) !== JSON.stringify(request.time_range)
      || actual.expected_snapshot_sha256 !== request.expected_snapshot_sha256
      || (request.expected_snapshot_sha256 && page.snapshot_sha256 !== request.expected_snapshot_sha256)
      || !Number.isInteger(page.total_hits) || page.total_hits < 0 || page.total_hits > record.chunk_count
      || !Array.isArray(page.hits) || page.hits.length !== Math.min(request.limit, Math.max(0, page.total_hits - request.offset))
      || !Array.isArray(page.sources) || page.sources.length !== page.hits.length
      || !Array.isArray(page.translations) || page.translations.length !== page.hits.length) throw new Error("课堂译文检索来源或分页校验失败。");
    translationClient.index(record, request.language, {capture_id: record.capture_id, language: request.language,
      chunk_count: record.chunk_count, entries: page.coverage});
    if (page.total_hits > page.coverage.filter(entry => entry.state === "completed").length) throw new Error("课堂译文检索计数校验失败。");
    let previous = -1;
    for (let i = 0; i < page.hits.length; i++) {
      const hit = page.hits[i], source = page.sources[i], translated = page.translations[i];
      if (!Number.isInteger(hit.sequence) || hit.sequence <= previous || hit.sequence >= record.chunk_count
        || source?.sequence !== hit.sequence || translated?.sequence !== hit.sequence) throw new Error("课堂译文检索顺序校验失败。");
      const entry = page.coverage[hit.sequence], chunk = record.chunks[hit.sequence];
      if (entry.state !== "completed" || entry.source_transcript_sha256 !== source.result_sha256
        || translationClient.eligibility(source.result) !== "pending") throw new Error("课堂译文检索进度校验失败。");
      await translationClient.validate(record, request.language, entry, translated, source, rawClient, signal);
      const start = chunk.start_sample / 16000, end = (chunk.start_sample + chunk.sample_count) / 16000;
      if (hit.source_transcript_sha256 !== source.result_sha256 || hit.translation_sha256 !== translated.translation_sha256
        || hit.text !== translated.result.translated_text || !searchClient.key(hit.text).includes(searchClient.key(actual.query))
        || hit.start_seconds !== start || hit.end_seconds !== end || !searchClient.overlap(start, end, actual.time_range)
        || hit.timestamp_recovery !== !!source.result.timestamp_recovery
        || hit.requires_numeric_review !== translated.result.numeric_review.requires_review
        || hit.crosses_requested_boundary !== !!(actual.time_range && (start < actual.time_range.start_seconds || end > actual.time_range.end_seconds))) throw new Error("课堂译文检索文字或时间校验失败。");
      previous = hit.sequence;
    }
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(searchClient.canonical({
      capture: record, language: actual.language, coverage: page.coverage, alignment: page.alignment}))));
    const sha = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    if (sha !== page.snapshot_sha256) throw new Error("课堂译文检索快照校验失败。");
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return page;
  }
  async function search(config, record, request, signal) {
    return validate(record, request, await searchClient.fetchPage(config, record, request, signal, "translations"), signal);
  }
  return {search, validate};
});

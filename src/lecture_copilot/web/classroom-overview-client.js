"use strict";
((root, factory) => {
  const api = factory(typeof module === "object" && module.exports ? require("./classroom-search-client.js") : root.LectureClassroomSearchClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomOverviewClient = api;
})(globalThis, client => {
  async function validate(record, request, page, signal) {
    const actual = page?.request;
    if (page?.schema_version !== "1" || page.kind !== "classroom_extractive_overview"
      || page.method !== "time-buckets-cues-v1" || !actual || actual.language !== request.language
      || !Number.isInteger(actual.max_highlights) || actual.max_highlights < 1 || actual.max_highlights > 24
      || actual.max_highlights !== request.max_highlights
      || JSON.stringify(actual.time_range) !== JSON.stringify(request.time_range)
      || actual.expected_snapshot_sha256 !== request.expected_snapshot_sha256
      || !Number.isInteger(page.eligible_segment_count) || page.eligible_segment_count < 0 || page.eligible_segment_count > 1200000
      || !Array.isArray(page.hits) || page.hits.length !== Math.min(actual.max_highlights, page.eligible_segment_count)
      || !Number.isInteger(page.omitted_segment_count) || page.omitted_segment_count !== page.eligible_segment_count - page.hits.length) throw new Error("课堂概览来源或选句计数校验失败。");
    const sourceRequest = {language: actual.language, query: "", time_range: actual.time_range,
      offset: 0, limit: actual.max_highlights, expected_snapshot_sha256: actual.expected_snapshot_sha256};
    await client.validate(record, sourceRequest, {...page, kind: "classroom_transcript_search",
      matching: "ascii-case-insensitive-literal-v1", request: sourceRequest, total_hits: page.hits.length}, signal);
    return page;
  }
  async function overview(config, record, request, signal) {
    return validate(record, request, await client.fetchPage(config, record, request, signal, "overview"), signal);
  }
  return {overview, validate};
});

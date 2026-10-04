"use strict";
((root, factory) => {
  const api = factory(typeof module === "object" && module.exports ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomSearchClient = api;
})(globalThis, rawClient => {
  const key = text => text.replace(/[A-Z]/g, c => String.fromCharCode(c.charCodeAt(0) + 32));
  const clean = text => text.replace(/^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/gu, "");
  const hash = text => typeof text === "string" && /^[0-9a-f]{64}$/.test(text);
  const finite = value => typeof value === "number" && Number.isFinite(value);
  const overlap = (start, end, range) => !range || (start === end
    ? range.start_seconds <= start && start < range.end_seconds : start < range.end_seconds && end > range.start_seconds);
  const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === "object"
    ? Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])])) : value;
  async function validate(record, request, page, signal) {
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    const actual = page?.request;
    if (page?.schema_version !== "1" || page.kind !== "classroom_transcript_search"
      || page.matching !== "ascii-case-insensitive-literal-v1" || page.time_basis !== "sample_offset_seconds"
      || JSON.stringify(page.capture) !== JSON.stringify(record) || !hash(page.snapshot_sha256)
      || !actual || actual.language !== request.language || actual.query !== clean(request.query)
      || actual.offset !== request.offset || actual.limit !== request.limit
      || JSON.stringify(actual.time_range) !== JSON.stringify(request.time_range)
      || actual.expected_snapshot_sha256 !== request.expected_snapshot_sha256
      || (request.expected_snapshot_sha256 && page.snapshot_sha256 !== request.expected_snapshot_sha256)
      || !Array.isArray(page.coverage) || page.coverage.length !== record.chunk_count
      || !Number.isInteger(page.total_hits) || page.total_hits < 0 || page.total_hits > 1200000
      || !Array.isArray(page.hits) || page.hits.length !== Math.min(request.limit, Math.max(0, page.total_hits - request.offset))
      || !Array.isArray(page.sources) || page.sources.length > page.hits.length) throw new Error("课堂检索来源或分页校验失败。");
    for (let i = 0; i < page.coverage.length; i++) {
      const entry = page.coverage[i];
      if (entry.sequence !== i || !["missing_transcript", "empty", "completed"].includes(entry.state)
        || (entry.state === "missing_transcript" ? entry.result_sha256 !== null : !hash(entry.result_sha256))) throw new Error("课堂检索进度校验失败。");
    }
    const sources = new Map(); let previousSource = -1;
    for (const source of page.sources) {
      rawClient.result(record, request.language, source);
      const status = page.coverage[source.sequence];
      if (source.sequence <= previousSource || status.state !== (clean(source.result.raw_text) ? "completed" : "empty")
        || status.result_sha256 !== source.result_sha256) throw new Error("课堂检索原文来源校验失败。");
      sources.set(source.sequence, source); previousSource = source.sequence;
    }
    const used = new Set(); let previous = [-1, -1];
    for (const hit of page.hits) {
      const source = sources.get(hit.sequence), segment = source?.result.segments[hit.segment_index];
      const start = source?.start_sample / 16000 + segment?.start_seconds;
      const end = source?.start_sample / 16000 + segment?.end_seconds;
      if (!Number.isInteger(hit.sequence) || !Number.isInteger(hit.segment_index) || !segment
        || (hit.sequence < previous[0] || hit.sequence === previous[0] && hit.segment_index <= previous[1])
        || hit.source_transcript_sha256 !== source.result_sha256 || hit.text !== segment.text || !clean(segment.text)
        || !key(segment.text).includes(key(actual.query)) || !overlap(start, end, actual.time_range)
        || !finite(hit.start_seconds) || !finite(hit.end_seconds) || hit.start_seconds !== start || hit.end_seconds !== end
        || hit.timestamp_recovery !== !!source.result.timestamp_recovery
        || hit.crosses_requested_boundary !== !!(actual.time_range && (start < actual.time_range.start_seconds || end > actual.time_range.end_seconds))) throw new Error("课堂检索原句或时间校验失败。");
      used.add(hit.sequence); previous = [hit.sequence, hit.segment_index];
    }
    if (used.size !== sources.size) throw new Error("课堂检索含无关原文来源。");
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(canonical({capture: record,
      language: actual.language, coverage: page.coverage}))));
    const sha = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    if (sha !== page.snapshot_sha256) throw new Error("课堂检索快照校验失败。");
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return page;
  }
  async function fetchPage(config, record, request, signal, endpoint = "transcripts") {
    if (!["transcripts", "translations", "overview"].includes(endpoint)) throw new Error("课堂检索范围无效。");
    if (typeof config.captures_url !== "string" || new URL(config.captures_url, location.href).origin !== location.origin) throw new Error("课堂检索配置无效。");
    const response = await fetch(`${config.captures_url}/${record.capture_id}/${endpoint === "overview" ? "overview" : endpoint + "/search"}`, {method: "POST", signal,
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(request), cache: "no-store", redirect: "error"});
    if (!response.ok) throw new Error({409: "文字进度已变化，请重新检索；旧分页已停止。", 413: "检索超过读取容量，请缩小分页；特别大的课堂可分段查看。",
      404: "课堂录制已不存在。", 422: "检索文字或时间范围无效，请检查已保存音频时长。"}[response.status] || "课堂检索失败，请重试。");
    const limit = 8 * 1024 * 1024, length = response.headers.get("Content-Length");
    if (!response.body || response.headers.get("Content-Type")?.split(";")[0] !== "application/json"
      || (length !== null && (!/^\d+$/.test(length) || Number(length) > limit))) {
      await response.body?.cancel().catch(() => {}); throw new Error("课堂检索回执超过容量或格式无效。");
    }
    const reader = response.body.getReader(), blocks = []; let bytes = 0, complete = false;
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (signal.aborted) throw new DOMException("Aborted", "AbortError");
        if (done) { complete = true; break; }
        bytes += value.byteLength;
        if (bytes > limit) throw new Error("课堂检索回执超过 8 MiB，已停止读取。");
        blocks.push(value);
      }
    } finally {
      if (!complete) await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
    if (!bytes || (length !== null && bytes !== Number(length))) throw new Error("课堂检索回执不完整。");
    return JSON.parse(await new Blob(blocks).text());
  }
  async function search(config, record, request, signal) {
    return validate(record, request, await fetchPage(config, record, request, signal), signal);
  }
  return {search, fetchPage, validate, key, clean, canonical, overlap};
});

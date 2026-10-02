"use strict";
(() => {
  const overlap = (s, range) => s.start_seconds === s.end_seconds
    ? range.start_seconds <= s.start_seconds && s.start_seconds < range.end_seconds
    : s.start_seconds < range.end_seconds && s.end_seconds > range.start_seconds;
  async function request(config, payload, signal) {
    const checkAbort = () => { if (signal.aborted) throw new DOMException("Aborted", "AbortError"); };
    checkAbort();
    if (typeof config.notes_url !== "string" || new URL(config.notes_url, location.href).origin !== location.origin) {
      throw new Error("摘录服务配置无效。");
    }
    const response = await fetch(config.notes_url, {method: "POST", signal,
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
    checkAbort();
    if (!response.ok) throw new Error(response.status === 422 ? "转录或时间范围无效，请核查后重试。" : "摘录服务失败，请重试。");
    const data = await response.json(), source = payload.transcript, range = payload.time_range;
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(source.raw_text));
    checkAbort();
    const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    const eligible = new Set(source.segments.flatMap((s, i) => s.text.trim() && overlap(s, range) ? [i] : []));
    let previous = -1;
    if (!data || data.schema_version !== "1" || data.method !== "time-buckets-lexical-v1"
      || data.request_id !== payload.request_id || data.source_text_sha256 !== hash
      || data.source?.sha256 !== source.source.sha256 || data.source?.filename !== source.source.filename
      || data.source?.size_bytes !== source.source.size_bytes || data.source_language !== source.language
      || data.source_duration_seconds !== source.duration_seconds
      || JSON.stringify(data.course ?? null) !== JSON.stringify(source.course ?? null)
      || data.time_range?.start_seconds !== range.start_seconds || data.time_range?.end_seconds !== range.end_seconds
      || data.eligible_segment_count !== eligible.size || !Array.isArray(data.highlights)
      || data.highlights.length > payload.max_highlights || (eligible.size && !data.highlights.length)
      || data.omitted_segment_count !== eligible.size - data.highlights.length
      || data.highlights.some(h => {
        if (!h || !Number.isInteger(h.segment_index)) return true;
        const s = source.segments[h?.segment_index];
        const invalid = !Number.isInteger(h?.segment_index) || !eligible.has(h.segment_index)
          || h.segment_index <= previous || h.text !== s?.text
          || h.start_seconds !== s?.start_seconds || h.end_seconds !== s?.end_seconds
          || h.crosses_requested_boundary !== (s.start_seconds < range.start_seconds || s.end_seconds > range.end_seconds);
        previous = h.segment_index;
        return invalid;
      })) throw new Error("摘录与原始转录校验失败，未显示结果。");
    const warnings = ["asr_unverified", "extractive_selection"];
    if (data.highlights.some(h => h.crosses_requested_boundary)) warnings.push("range_boundary_segments");
    if (source.timestamp_recovery) warnings.push("timestamp_recovery");
    if (!source.raw_text.trim()) warnings.push("no_speech");
    else if (!eligible.size) warnings.push("no_segments_in_range");
    if (JSON.stringify(data.warnings) !== JSON.stringify(warnings)) throw new Error("摘录来源提示校验失败。");
    return data;
  }
  window.LectureNotesClient = {request};
})();

"use strict";
(() => {
  // Match Python str.strip: NEL/separators are whitespace; BOM is content.
  const hasText = text => /[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u.test(text);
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
    if (!response.ok) throw new Error({422: "转录或时间范围无效，请核查后重试。", 409: "录音绑定的课程版本已变化，请取消课件关联，或重新打开课程后录音。", 404: "录音绑定的课程不存在。", 413: "课件关联超过处理上限，请取消课件关联后重试。"}[response.status] || "摘录服务失败，请重试。");
    return validate(await response.json(), payload, signal);
  }
  async function validate(data, payload, signal = new AbortController().signal) {
    const checkAbort = () => { if (signal.aborted) throw new DOMException("Aborted", "AbortError"); };
    checkAbort();
    const source = payload.transcript, range = payload.time_range;
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(source.raw_text));
    checkAbort();
    const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    const eligible = new Set(source.segments.flatMap((s, i) => hasText(s.text) && overlap(s, range) ? [i] : []));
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
    if (!hasText(source.raw_text)) warnings.push("no_speech");
    else if (!eligible.size) warnings.push("no_segments_in_range");
    if (JSON.stringify(data.warnings) !== JSON.stringify(warnings)) throw new Error("摘录来源提示校验失败。");
    const links = data.course_links;
    if (!payload.link_course && links != null) throw new Error("未请求的课件依据，校验失败。");
    if (payload.link_course) {
      const binding = source.course;
      const validLocator = l => l && ["page_number", "slide_number"].every(k => l[k] == null || Number.isInteger(l[k]) && l[k] > 0)
        && Array.isArray(l.section_path) && l.section_path.every(v => typeof v === "string");
      // Explicit Python str.split whitespace: includes NEL/separators, excludes BOM.
      const normalize = text => text.normalize("NFKC").toLowerCase()
        .replace(/[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+/gu, " ")
        .replace(/^ | $/g, "");
      const cjk = c => /[\u3400-\u9fff]/u.test(c);
      const matches = (label, text) => {
        const phrase = normalize(label), speech = normalize(text);
        const points = Array.from(phrase);
        if (points.length < 2 || points.length > 120) return false;
        const escaped = phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const left = !cjk(points[0]) && /[\p{L}\p{N}]/u.test(points[0]) ? "(?<![\\p{L}\\p{N}_])" : "";
        const right = !cjk(points.at(-1)) && /[\p{L}\p{N}]/u.test(points.at(-1)) ? "(?![\\p{L}\\p{N}_])" : "";
        return new RegExp(left + escaped + right, "u").test(speech);
      };
      if (!links || links.method !== "exact-label-v1" || !binding
        || JSON.stringify(links.course) !== JSON.stringify(binding)
        || !Array.isArray(links.sources) || !Array.isArray(links.segments)
        || links.segments.length !== data.highlights.length
        || new Set(links.sources.map(s => s.source?.id)).size !== links.sources.length
        || links.sources.some(s => typeof s.source?.filename !== "string" || !/^[0-9a-f]{64}$/.test(s.source?.sha256))
        || links.segments.some((g, i) => {
          const h = data.highlights[i];
          return g.segment_index !== h.segment_index || !Number.isInteger(g.omitted_matches) || g.omitted_matches < 0
            || !Array.isArray(g.matches) || g.matches.length > 3
            || new Set(g.matches.map(e => `${e.category}:${e.item_index}`)).size !== g.matches.length
            || g.matches.some(e => !["topics", "glossary", "acronyms", "formulas"].includes(e.category)
              || !["confirmed", "extracted"].includes(e.status) || !Number.isInteger(e.item_index) || e.item_index < 0
              || e.status !== (["glossary", "acronyms"].includes(e.category) ? "confirmed" : "extracted")
              || typeof e.label !== "string" || !matches(e.label, h.text)
              || [e.value, e.original_label, e.original_value].some(v => typeof v !== "string")
              || !Array.isArray(e.evidence) || !e.evidence.length
              || e.evidence.some(ref => !links.sources.some(s => s.source.id === ref.source_document_id)
                || typeof ref.quote !== "string" || !Number.isInteger(ref.start_char) || ref.start_char < 0
                || !Number.isInteger(ref.end_char) || ref.end_char - ref.start_char !== Array.from(ref.quote).length
                || !validLocator(ref.locator) || !Array.isArray(ref.additional_locators)
                || ref.additional_locators.some(l => !validLocator(l))));
        })) throw new Error("课件关联来源校验失败。");
    }
    return data;
  }
  window.LectureNotesClient = {request, validate};
})();


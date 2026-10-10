"use strict";
((root, factory) => {
  const node = typeof module === "object" && module.exports;
  const load = (path, name) => node ? require(path) : root[name];
  const api = factory(load("./classroom-live-client.js", "LectureClassroomLiveClient"),
    load("./classroom-transcript-client.js", "LectureClassroomTranscriptClient"),
    load("./classroom-translation-client.js", "LectureClassroomTranslationClient"),
    load("./classroom-summary-client.js", "LectureClassroomSummaryClient"),
    load("./classroom-live-review-client.js", "LectureClassroomLiveReviewClient"));
  if (node) module.exports = api; else root.LectureClassroomReviewExportClient = api;
})(globalThis, (live, raw, translations, summaries, review) => {
  const MAX_BYTES = 16 * 1024 * 1024;
  const aborted = signal => { if (signal.aborted) throw new DOMException("Aborted", "AbortError"); };
  async function bundle(value, view = {}, signal = new AbortController().signal) {
    aborted(signal); value = structuredClone(value); view = structuredClone(view);
    if (!value?.record || !["text", "summary"].includes(value.mode) || !value.entry
      || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value.record.capture_id)) throw new Error("请先打开已核验的回看内容。");
    const record = value.record, language = record.live_plan.language, entry = value.entry;
    live.checkRecord(record, record);
    if (review.historyEntries(record, value.mode, [entry], view.time_range ?? null).length !== 1) throw new Error("所选内容不在已应用的查看范围。");
    let sources, translation = null, summary = null, selection = null;
    if (value.mode === "text") {
      const original = raw.result(record, language, value.original);
      if (original.sequence !== entry.sequence || original.result_sha256 !== entry.result_sha256
        || original.result.source.sha256 !== entry.source_sha256
        || (entry.translation?.state ?? null) !== value.translationState
        || (value.translationState !== null && !Object.hasOwn(translations.labels, value.translationState))) throw new Error("导出原文进度与已选回执不一致。");
      sources = [original];
      if (entry.translation?.state === "completed") {
        if (!value.translation) throw new Error("已保存译文回执缺失。");
        await translations.validate(record, language, entry.translation, value.translation, original, raw, signal);
        translation = value.translation;
      } else if (value.translation) throw new Error("导出包含未核验译文。");
      if (view.matches) {
        const matched = review.segmentMatches(value, view.query ?? "", view.time_range ?? null);
        if (!matched.total) throw new Error("没有可导出的匹配原句。");
        selection = {matching: "ascii-case-insensitive-literal-v1", query: matched.query,
          time_range: view.time_range ?? null, total: matched.total, segments: matched.hits.map(({segment, segment_index}) => ({
            id: `${original.sequence}:${segment_index}`, sequence: original.sequence, segment_index,
            start_seconds: original.start_sample / 16000 + segment.start_seconds,
            end_seconds: original.start_sample / 16000 + segment.end_seconds, text: segment.text}))};
      }
    } else {
      if (view.matches) throw new Error("匹配原句导出仅适用于所选原文段。");
      summary = summaries.verify(record, language, value.summary, value.originals ?? []);
      if (entry.state !== "completed" || summary.end_sequence !== entry.end_sequence || summary.summary_sha256 !== entry.summary_sha256
        || summary.output.input_sha256 !== entry.input_sha256) throw new Error("导出摘要进度与已选回执不一致。");
      sources = value.originals;
    }
    aborted(signal);
    return {schema_version: "1", kind: "classroom_review_bundle", source_validation: "receipt-contracts-v1",
      scope: selection ? "original_segment_matches" : value.mode === "text" ? "whole_audio_chunk" : "whole_summary_window",
      capture_snapshot: record, requested_language: language, index_entry: entry,
      view_time_range: view.time_range ?? null, selection, original_receipts: sources,
      translation_receipt: translation, translation_state: value.mode === "text" ? value.translationState : null,
      translation_alignment: translation ? "whole-audio-chunk-v1" : null, summary_receipt: summary,
      audio_included: false, inference_performed: false};
  }
  function readable(value) {
    const record = value.capture_snapshot, lines = ["Lecture Copilot · 已保存课堂学习资料",
      `课堂：${record.title ?? record.capture_id}`, `课堂 ID：${record.capture_id}`,
      `快照状态：${record.state}；快照已保存 ${record.total_samples / 16000} 秒；请求语言：${value.requested_language}`,
      "来源回执已核验；识别、译文与摘要可能有误，请核对原句和录音。",
      "本文件不包含录音，也不会补出未保存或未处理的内容。"];
    if (value.view_time_range) lines.push(`查看范围：课堂 ${value.view_time_range.start_seconds}–${value.view_time_range.end_seconds} 秒；完整音频段／摘要窗不因范围而截断。`);
    for (const r of value.original_receipts) lines.push(`来源音频段 ${r.sequence + 1}：${r.start_sample / 16000}–${(r.start_sample + r.sample_count) / 16000} 秒；音频 SHA256 ${r.result.source.sha256}；原文回执 SHA256 ${r.result_sha256}${r.result.timestamp_recovery ? "；时间戳经过恢复，请复核" : ""}`);
    if (value.selection) {
      lines.push("", `匹配原句（全部 ${value.selection.total} 条，保留跨边界原句）：关键词 ${JSON.stringify(value.selection.query)}`,
        "译文按整段音频对齐，此摘录未提供句级译文。完整原文和已有译文回执可下载对应 JSON 核查。");
      for (const s of value.selection.segments) lines.push(`\n原句 ${s.id} · 课堂 ${s.start_seconds}–${s.end_seconds} 秒`, s.text);
    } else if (value.summary_receipt) {
      const summary = value.summary_receipt;
      lines.push("", `中文摘要 · 模型 ${summary.output.model_name} · 摘要回执 SHA256 ${summary.summary_sha256}`);
      if (!summary.output.draft.points.length) lines.push("此窗口没有可总结的已保存识别文字。");
      for (const point of summary.output.draft.points) {
        lines.push("", point.text);
        for (const id of point.citations) {
          const s = summary.source.segments.find(item => item.id === id), chunk = record.chunks[s.sequence];
          lines.push(`原句 ${id} · 课堂 ${chunk.start_sample / 16000 + s.start_seconds}–${chunk.start_sample / 16000 + s.end_seconds} 秒`, s.text);
        }
      }
      lines.push("", "完整窗口原文（包括未引用原句）：");
      for (const r of value.original_receipts) lines.push(`\n音频段 ${r.sequence + 1} · 原始识别`, r.result.raw_text);
    } else {
      const r = value.original_receipts[0]; lines.push("", "完整识别原文：", r.result.raw_text);
      if (value.translation_receipt) lines.push("", "已保存中文译文（整段对齐）：", value.translation_receipt.result.translated_text,
        translations.recoveryWarning(value.translation_receipt.result)
        + (value.translation_receipt.result.numeric_review.requires_review ? "原文与译文数字表面值不同，请核查。" : "数字表面核查未发现差异，不代表译文含义准确。"));
      else lines.push("", value.translation_state ? translations.labels[value.translation_state] : "本堂课未开启自动翻译。");
      lines.push("", "原文分句与课堂时间：");
      r.result.segments.forEach((s, i) => lines.push(`\n原句 ${r.sequence}:${i} · 课堂 ${r.start_sample / 16000 + s.start_seconds}–${r.start_sample / 16000 + s.end_seconds} 秒`, s.text));
    }
    return lines.join("\n") + "\n";
  }
  async function file(value, format, view = {}, signal = new AbortController().signal) {
    if (!["json", "txt"].includes(format)) throw new Error("导出格式无效。");
    const checked = await bundle(value, view, signal);
    const content = format === "json" ? JSON.stringify(checked, null, 2) + "\n" : readable(checked);
    const bytes = new TextEncoder().encode(content); aborted(signal);
    if (bytes.byteLength > MAX_BYTES) throw new Error("所选学习资料超过 16 MiB，未生成部分文件。");
    const index = checked.index_entry.sequence ?? checked.index_entry.end_sequence;
    return {content, mime: format === "json" ? "application/json" : "text/plain;charset=utf-8",
      filename: `classroom-review-${checked.capture_snapshot.capture_id}-${checked.summary_receipt ? "summary" : "text"}-${index}-${checked.selection ? "matches" : "full"}-${checked.requested_language}.${format}`};
  }
  return {bundle, readable, file, MAX_BYTES};
});

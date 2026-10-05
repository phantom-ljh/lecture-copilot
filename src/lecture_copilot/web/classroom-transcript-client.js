"use strict";
((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomTranscriptClient = api;
})(globalThis, () => {
  const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  const finite = value => typeof value === "number" && Number.isFinite(value);
  function index(record, language, value) {
    if (value?.capture_id !== record.capture_id || value.language !== language
      || value.chunk_count !== record.chunk_count || !Array.isArray(value.completed)
      || value.completed.length > record.chunk_count) throw new Error("转录进度回执无效。");
    if (JSON.stringify(value.decoding_hints ?? null) !== JSON.stringify(record.decoding_hints ?? null))
      throw new Error("课堂术语配置已改变，请重新打开录制。");
    let previous = -1;
    for (const item of value.completed) {
      const chunk = record.chunks[item.sequence];
      if (!Number.isInteger(item.sequence) || item.sequence <= previous || !chunk
        || item.source_sha256 !== chunk.sha256 || !hash(item.result_sha256)) throw new Error("转录进度来源不一致。");
      previous = item.sequence;
    }
    return value;
  }
  function result(record, language, value) {
    const chunk = record.chunks[value?.sequence], source = value?.result?.source, raw = value?.result;
    if (value?.capture_id !== record.capture_id || value.requested_language !== language || !chunk
      || value.start_sample !== chunk.start_sample || value.sample_count !== chunk.sample_count
      || !hash(value.result_sha256) || source?.sha256 !== chunk.sha256 || source?.size_bytes !== chunk.size_bytes
      || source?.filename !== `classroom-${record.capture_id}-${String(chunk.sequence).padStart(3, "0")}.wav`
      || JSON.stringify(raw.decoding_hints ?? null) !== JSON.stringify(language === "en" ? record.decoding_hints ?? null : null)
      || raw.course !== null || raw.corrected_text !== null || raw.sample_rate !== 16000 || raw.channels !== 1
      || raw.duration_seconds !== chunk.sample_count / 16000 || !finite(raw.inference_seconds) || raw.inference_seconds < 0
      || typeof raw.engine !== "string" || typeof raw.model_name !== "string" || typeof raw.language !== "string"
      || (language !== "auto" && raw.language !== language)
      || typeof raw.raw_text !== "string" || Array.from(raw.raw_text).length > 200000
      || !Array.isArray(raw.segments) || raw.segments.length > 5000) throw new Error("转录结果与音频来源不一致。");
    let previous = 0;
    for (const segment of raw.segments) {
      if (!finite(segment.start_seconds) || !finite(segment.end_seconds) || segment.start_seconds < previous
        || segment.end_seconds < segment.start_seconds || segment.end_seconds > raw.duration_seconds + 1
        || typeof segment.text !== "string" || Array.from(segment.text).length > 10000) throw new Error("转录时间或原文无效。");
      previous = segment.start_seconds;
    }
    if (raw.segments.map(segment => segment.text).join("") !== raw.raw_text) throw new Error("转录原文不完整。");
    return value;
  }
  class Queue {
    constructor(config, record, language, notify) {
      this.config = config; this.record = structuredClone(record); this.language = language; this.notify = notify;
      this.active = false; this.controller = null; this.completed = new Set(); this.error = "";
    }
    cancel() { this.active = false; this.controller?.abort(); }
    async run() {
      if (this.active) return;
      this.active = true; this.error = ""; this.controller = new AbortController(); const owner = this.controller;
      this.notify(this);
      try {
        const base = `${this.config.captures_url}/${this.record.capture_id}`;
        const status = await this.fetch(`${base}/transcripts?language=${this.language}`, {}, owner.signal, 15000);
        const progress = index(this.record, this.language, status);
        if (!this.active || owner.signal.aborted) return;
        this.completed = new Set(progress.completed.map(item => item.sequence)); this.notify(this);
        for (const chunk of this.record.chunks) {
          if (!this.active || owner.signal.aborted) return;
          if (this.completed.has(chunk.sequence)) continue;
          const value = await this.fetch(`${base}/chunks/${chunk.sequence}/transcript`, {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({language: this.language})
          }, owner.signal, (this.config.asr_timeout_seconds + 90) * 1000);
          if (!this.active || owner.signal.aborted) return;
          result(this.record, this.language, value);
          if (value.sequence !== chunk.sequence) throw new Error("转录片段顺序不一致。");
          this.completed.add(chunk.sequence); this.notify(this);
        }
      } catch (error) {
        if (!owner.signal.aborted) this.error = error.name === "TimeoutError"
          ? "转录等待超时；当前服务端片段可能继续保存，请刷新进度核查。" : error.message || "转录等待失败。";
      } finally {
        if (this.controller === owner) { this.active = false; this.controller = null; this.notify(this); }
      }
    }
    async fetch(url, options, signal, milliseconds) {
      const timeout = AbortSignal.timeout(milliseconds);
      const response = await fetch(url, {...options, signal: AbortSignal.any([signal, timeout]), cache: "no-store", redirect: "error"});
      if (!response.ok) throw new Error({502: "本段识别失败，已保存原音频未改变。", 503: "本地 ASR 尚未配置或暂不可用。",
        504: "本段识别超时，可重试未完成片段。", 409: "录制尚未结束或来源发生冲突。", 413: "本地转录存储容量不足。",
        404: "录制或音频段已不存在。"}[response.status] || "转录操作失败，请重试。");
      return response.json();
    }
  }
  async function exportFile(config, record, language, format, signal, collection = "transcripts") {
    if (!["transcripts", "translations", "notes"].includes(collection) || !["json", "txt"].includes(format) || !["en", "zh", "auto"].includes(language) || record.state === "open") throw new Error("请先结束录制，再导出已保存的文字。");
    const response = await fetch(`${config.captures_url}/${record.capture_id}/${collection}/export?language=${language}&format=${format}`,
      {signal, cache: "no-store", redirect: "error"});
    const limit = 32 * 1024 * 1024, mime = format === "json" ? "application/json" : "text/plain";
    const length = response.headers.get("Content-Length");
    if (signal.aborted || !response.ok || !response.body || response.headers.get("Content-Type")?.split(";")[0] !== mime
      || (length !== null && (!/^\d+$/.test(length) || Number(length) > limit))) {
      await response.body?.cancel().catch(() => {});
      if (signal.aborted) throw new DOMException("Aborted", "AbortError");
      throw new Error(response.status === 413 ? (collection === "notes" ? "整堂课导出超过 32 MiB，请分别下载各段摘录 JSON。" : collection === "translations" ? "整堂课导出超过 32 MiB，请打开各段双语文字并下载本段 JSON。" : "整堂课导出超过 32 MiB，请分别下载各段原始 JSON。") : "导出失败，请检查录制状态与本地数据后重试。");
    }
    const reader = response.body.getReader(), blocks = []; let bytes = 0, complete = false;
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (signal.aborted) throw new DOMException("Aborted", "AbortError");
        if (done) { complete = true; break; }
        bytes += value.byteLength;
        if (bytes > limit) throw new Error("整堂课导出超过 32 MiB，已停止读取。");
        blocks.push(value);
      }
    } finally {
      if (!complete) await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
    if (!bytes || (length !== null && bytes !== Number(length))) throw new Error("导出文件不完整。");
    const blob = new Blob(blocks, {type: mime});
    if (format === "json" && collection === "transcripts") {
      const value = JSON.parse(await blob.text());
      validateExport(record, language, value);
    }
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return blob;
  }
  function validateExport(record, language, value) {
    if (value?.schema_version !== "1" || value.kind !== "classroom_raw_transcripts"
      || value.time_basis !== "sample_offset_seconds" || value.sample_rate !== 16000
      || value.requested_language !== language || JSON.stringify(value.capture) !== JSON.stringify(record)
      || !Array.isArray(value.transcripts) || value.transcripts.length !== record.chunk_count) throw new Error("整堂课导出来源不一致。");
    const missing = [];
    value.transcripts.forEach((item, sequence) => {
      if (item === null) { missing.push(sequence); return; }
      result(record, language, item);
      if (item.sequence !== sequence) throw new Error("整堂课导出片段顺序不一致。");
    });
    if (JSON.stringify(value.missing_sequences) !== JSON.stringify(missing)
      || value.completed_count !== record.chunk_count - missing.length || value.complete !== (missing.length === 0)) throw new Error("整堂课导出进度不一致。");
    return value;
  }
  return {index, result, Queue, exportFile, validateExport};
});

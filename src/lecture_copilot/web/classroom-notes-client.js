"use strict";
((root, factory) => {
  const api = factory(root.LectureClassroomTranscriptClient, root.LectureNotesClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomNotesClient = api;
})(globalThis, (rawClient, notesClient) => {
  const states = ["missing_transcript", "pending", "completed"];
  const labels = {missing_transcript: "尚未转录", pending: "尚未生成摘录", completed: "已有摘录"};
  const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  function index(record, language, value) {
    if (value?.capture_id !== record.capture_id || value.language !== language || value.chunk_count !== record.chunk_count
      || !Array.isArray(value.entries) || value.entries.length !== record.chunk_count) throw new Error("摘录进度来源不一致。");
    value.entries.forEach((entry, sequence) => {
      if (entry?.sequence !== sequence || !states.includes(entry.state)
        || (entry.state === "missing_transcript" ? entry.source_transcript_sha256 !== null : !hash(entry.source_transcript_sha256))
        || (entry.state === "completed" ? !hash(entry.notes_sha256) : entry.notes_sha256 !== null)) throw new Error("摘录进度回执无效。");
    });
    return value;
  }
  async function requestId(record, language, entry) {
    // Same UUIDv5 namespace and fixed profile as capture.notes.notes_request.
    if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(record.capture_id)) throw new Error("录制标识无效。");
    const namespace = Uint8Array.from(record.capture_id.replaceAll("-", "").match(/../g), x => parseInt(x, 16));
    const name = new TextEncoder().encode(`notes-v1:${entry.sequence}:${language}:${entry.source_transcript_sha256}`);
    const bytes = new Uint8Array(namespace.length + name.length); bytes.set(namespace); bytes.set(name, namespace.length);
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-1", bytes)).slice(0, 16);
    digest[6] = (digest[6] & 15) | 80; digest[8] = (digest[8] & 63) | 128;
    const hex = Array.from(digest, x => x.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  }
  async function validate(record, language, entry, value, raw, signal) {
    rawClient.result(record, language, raw);
    const chunk = record.chunks[entry.sequence];
    if (!chunk || value?.capture_id !== record.capture_id || value.sequence !== entry.sequence
      || value.requested_language !== language || value.start_sample !== chunk.start_sample || value.sample_count !== chunk.sample_count
      || value.source_transcript_sha256 !== entry.source_transcript_sha256 || raw.sequence !== entry.sequence
      || raw.result_sha256 !== entry.source_transcript_sha256 || !hash(value.notes_sha256)
      || (entry.state === "completed" && value.notes_sha256 !== entry.notes_sha256)) throw new Error("摘录来源校验失败。");
    await notesClient.validate(value.result, {request_id: await requestId(record, language, entry), transcript: raw.result,
      time_range: {start_seconds: 0, end_seconds: raw.result.duration_seconds}, max_highlights: 6, link_course: false}, signal);
    return value;
  }
  class Queue {
    constructor(config, record, language, notify) {
      this.config = config; this.record = structuredClone(record); this.language = language; this.notify = notify;
      this.active = false; this.controller = null; this.entries = []; this.error = "";
    }
    cancel() { this.active = false; this.controller?.abort(); }
    async fetch(path, options, owner) {
      const response = await fetch(`${this.config.captures_url}/${this.record.capture_id}${path}`, {...options,
        signal: AbortSignal.any([owner.signal, AbortSignal.timeout(15000)]), cache: "no-store", redirect: "error"});
      if (!response.ok) throw new Error({413: "摘录存储容量不足。", 409: "原始转录来源发生冲突。",
        404: "录制或原文已不存在。", 502: "摘录生成失败，原文未改变。"}[response.status] || "摘录读取失败，请刷新重试。");
      return response.json();
    }
    async run() {
      if (this.active) return;
      this.active = true; this.error = ""; this.controller = new AbortController(); const owner = this.controller; this.notify(this);
      try {
        this.entries = index(this.record, this.language, await this.fetch(`/notes?language=${this.language}`, {}, owner)).entries;
        if (!this.active || owner.signal.aborted) return;
        this.notify(this);
        for (const entry of this.entries) {
          if (!this.active || owner.signal.aborted) return;
          if (entry.state !== "pending") continue;
          const raw = await this.fetch(`/chunks/${entry.sequence}/transcript?language=${this.language}`, {}, owner);
          if (!this.active || owner.signal.aborted) return;
          rawClient.result(this.record, this.language, raw);
          if (raw.sequence !== entry.sequence || raw.result_sha256 !== entry.source_transcript_sha256) throw new Error("摘录队列原文来源不一致。");
          const value = await this.fetch(`/chunks/${entry.sequence}/notes`, {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({language: this.language, source_transcript_sha256: entry.source_transcript_sha256})}, owner);
          if (!this.active || owner.signal.aborted) return;
          await validate(this.record, this.language, entry, value, raw, owner.signal);
          if (!this.active || owner.signal.aborted) return;
          entry.state = "completed"; entry.notes_sha256 = value.notes_sha256; this.notify(this);
        }
      } catch (error) {
        if (!owner.signal.aborted) this.error = error.name === "TimeoutError" ? "等待超时，当前摘录可能继续保存，请刷新核查。" : error.message;
      } finally {
        if (this.controller === owner) { this.active = false; this.controller = null; this.notify(this); }
      }
    }
  }
  async function validateExport(record, language, payload, signal) {
    if (payload?.schema_version !== "1" || payload.kind !== "classroom_extractive_notes" || payload.sample_rate !== 16000
      || payload.time_basis !== "sample_offset_seconds" || payload.requested_language !== language
      || JSON.stringify(payload.capture) !== JSON.stringify(record) || !Array.isArray(payload.entries)
      || payload.entries.length !== record.chunk_count) throw new Error("摘录导出来源不一致。");
    const counts = Object.fromEntries(states.map(s => [s, 0]));
    for (let sequence = 0; sequence < payload.entries.length; sequence++) {
      const entry = payload.entries[sequence];
      if (entry.sequence !== sequence || !states.includes(entry.state)) throw new Error("摘录导出顺序无效。");
      counts[entry.state]++;
      let projected = [];
      if (entry.state === "missing_transcript") {
        if (entry.transcript !== null || entry.notes !== null) throw new Error("摘录导出缺失状态不一致。");
      } else {
        rawClient.result(record, language, entry.transcript);
        if (entry.transcript.sequence !== sequence) throw new Error("摘录原文顺序不一致。");
        if (entry.state === "completed") {
          await validate(record, language, {sequence, state: "completed", source_transcript_sha256: entry.transcript.result_sha256,
            notes_sha256: entry.notes?.notes_sha256}, entry.notes, entry.transcript, signal);
          projected = entry.notes.result.highlights.map(h => ({segment_index: h.segment_index,
            start_seconds: record.chunks[sequence].start_sample / 16000 + h.start_seconds,
            end_seconds: record.chunks[sequence].start_sample / 16000 + h.end_seconds, text: h.text}));
        } else if (entry.notes !== null) throw new Error("摘录导出状态不一致。");
      }
      if (JSON.stringify(entry.classroom_highlights) !== JSON.stringify(projected)) throw new Error("摘录课堂时间校验失败。");
    }
    if (!payload.counts || states.some(s => payload.counts[s] !== counts[s])) throw new Error("摘录导出计数不一致。");
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return payload;
  }
  return {index, validate, requestId, Queue, labels, validateExport};
});

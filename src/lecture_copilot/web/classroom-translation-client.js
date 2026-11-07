"use strict";
((root, factory) => {
  const api = factory(typeof module === "object" && module.exports ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomTranslationClient = api;
})(globalThis, rawClient => {
  const states = ["missing_transcript", "empty", "unsupported_language", "unsupported_text", "pending", "completed"];
  const labels = {missing_transcript: "尚未转录", empty: "原始识别为空", unsupported_language: "仅支持英语译中文",
    unsupported_text: "原文超过 6000 字符或含不支持的字符", pending: "尚未保存译文", completed: "已有译文"};
  const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  function eligibility(raw) {
    if (!raw) return "missing_transcript";
    if (/^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*$/.test(raw.raw_text)) return "empty";
    if (raw.language !== "en") return "unsupported_language";
    if (Array.from(raw.raw_text).length > 6000 || /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(raw.raw_text)) return "unsupported_text";
    return "pending";
  }
  function index(record, language, value) {
    if (value?.capture_id !== record.capture_id || value.language !== language || value.chunk_count !== record.chunk_count
      || !Array.isArray(value.entries) || value.entries.length !== record.chunk_count) throw new Error("翻译进度来源不一致。");
    value.entries.forEach((entry, sequence) => {
      if (entry?.sequence !== sequence || !states.includes(entry.state)
        || (entry.state === "missing_transcript" ? entry.source_transcript_sha256 !== null : !hash(entry.source_transcript_sha256))
        || (entry.state === "completed" ? !hash(entry.translation_sha256) : entry.translation_sha256 !== null)) throw new Error("翻译进度回执无效。");
    });
    return value;
  }
  function receipt(record, language, entry, value) {
    const chunk = record.chunks[entry.sequence], result = value?.result;
    if (!chunk || value?.capture_id !== record.capture_id || value.sequence !== entry.sequence || value.requested_language !== language
      || value.source_transcript_sha256 !== entry.source_transcript_sha256 || value.start_sample !== chunk.start_sample
      || value.sample_count !== chunk.sample_count || !hash(value.translation_sha256)
      || (entry.state === "completed" && value.translation_sha256 !== entry.translation_sha256)
      || result?.source_language !== "en" || result.target_language !== "zh-Hans" || typeof result.source_text !== "string"
      || Array.from(result.source_text).length > 6000 || !hash(result.source_sha256) || !hash(result.model_sha256)
      || !hash(result.tokenizer_sha256) || result.engine !== "ctranslate2-marian" || result.model_name !== "opus-mt-en-zh"
      || typeof result.engine_version !== "string" || !Number.isFinite(result.inference_seconds) || result.inference_seconds < 0
      || typeof result.translated_text !== "string" || !result.translated_text.trim() || Array.from(result.translated_text).length > 30000
      || !Array.isArray(result.chunks) || !result.chunks.length || result.chunks.length > 64
      || result.chunks.some(c => typeof c?.source_text !== "string" || !c.source_text || Array.from(c.source_text).length > 400
        || typeof c.translated_text !== "string" || Array.from(c.translated_text).length > 2000
        || (!c.translated_text.trim() && c.source_text.trim())
        || (c.decode_recovery != null && c.decode_recovery !== "punctuation_split_after_decode_limit"))
      || result.chunks.map(c => c.source_text).join("") !== result.source_text
      || result.chunks.filter(c => c.translated_text).map(c => c.translated_text).join("\n") !== result.translated_text
      || !result.numeric_review || !["arabic-decimal-presence-v1", "scaled-number-presence-v2"].includes(result.numeric_review.policy)
      || typeof result.numeric_review.requires_review !== "boolean"
      || ["source_numbers", "target_numbers", "unmatched_source_numbers", "unexpected_target_numbers"].some(k =>
        !Array.isArray(result.numeric_review[k]) || result.numeric_review[k].some(x => typeof x !== "string"))) throw new Error("译文来源或内容校验失败。");
    return value;
  }
  async function validate(record, language, entry, value, raw, rawClient, signal) {
    rawClient.result(record, language, raw); receipt(record, language, entry, value);
    if (raw.sequence !== entry.sequence || raw.result_sha256 !== value.source_transcript_sha256
      || raw.result.raw_text !== value.result.source_text || raw.result.language !== "en") throw new Error("译文与原始转录不一致。");
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(raw.result.raw_text));
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    const actual = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    if (actual !== value.result.source_sha256) throw new Error("译文原文指纹不一致。");
    return value;
  }
  class Queue {
    constructor(config, record, language, notify) {
      this.config = config; this.record = structuredClone(record); this.language = language; this.notify = notify;
      this.active = false; this.controller = null; this.entries = []; this.error = "";
    }
    cancel() { this.active = false; this.controller?.abort(); }
    async fetch(path, options, owner, duration = 15000) {
      const response = await fetch(`${this.config.captures_url}/${this.record.capture_id}${path}`, {...options,
        signal: AbortSignal.any([owner.signal, AbortSignal.timeout(duration)]), cache: "no-store", redirect: "error"});
      if (!response.ok) throw new Error({429: "翻译服务繁忙，原文与录音已保留，请稍后重试。", 503: "本地翻译模型不可用。", 504: "翻译超时，请刷新后继续。", 502: "本段翻译失败，原文未改变。",
        413: "翻译存储容量不足。", 409: "原始转录来源发生冲突。", 404: "录制或原文已不存在。", 422: "原文不适用于当前翻译器。"}[response.status] || "翻译读取失败，请重试。");
      return response.json();
    }
    async run() {
      if (this.active) return;
      this.active = true; this.controller = new AbortController(); const owner = this.controller; this.notify(this);
      try {
        this.entries = index(this.record, this.language, await this.fetch(`/translations?language=${this.language}`, {}, owner)).entries;
        if (!this.active || owner.signal.aborted) return;
        this.notify(this);
        for (const entry of this.entries) {
          if (!this.active || owner.signal.aborted) return;
          if (entry.state !== "pending") continue;
          const raw = await this.fetch(`/chunks/${entry.sequence}/transcript?language=${this.language}`, {}, owner);
          if (!this.active || owner.signal.aborted) return;
          rawClient.result(this.record, this.language, raw);
          if (raw.sequence !== entry.sequence || raw.result_sha256 !== entry.source_transcript_sha256 || eligibility(raw.result) !== "pending") throw new Error("翻译队列原文来源不一致。");
          const value = await this.fetch(`/chunks/${entry.sequence}/translation`, {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({language: this.language, source_transcript_sha256: entry.source_transcript_sha256})}, owner,
            (this.config.translation_timeout_seconds + 90) * 1000);
          if (!this.active || owner.signal.aborted) return;
          await validate(this.record, this.language, entry, value, raw, rawClient, owner.signal);
          if (!this.active || owner.signal.aborted) return;
          entry.state = "completed"; entry.translation_sha256 = value.translation_sha256; this.notify(this);
        }
      } catch (error) {
        if (!owner.signal.aborted) this.error = error.name === "TimeoutError" ? "等待超时，服务端当前译文可能继续保存，请刷新核查。" : error.message;
      } finally {
        if (this.controller === owner) { this.active = false; this.controller = null; this.notify(this); }
      }
    }
  }
  async function validateExport(record, language, payload, rawClient, signal) {
    if (payload?.schema_version !== "1" || payload.kind !== "classroom_bilingual_transcripts" || payload.sample_rate !== 16000
      || payload.time_basis !== "sample_offset_seconds" || payload.requested_language !== language
      || JSON.stringify(payload.capture) !== JSON.stringify(record) || !Array.isArray(payload.entries)
      || payload.entries.length !== record.chunk_count) throw new Error("双语导出来源不一致。");
    const counts = Object.fromEntries(states.map(s => [s, 0]));
    for (const entry of payload.entries) {
      const sequence = Object.values(counts).reduce((a, b) => a + b, 0);
      if (entry.sequence !== sequence || !states.includes(entry.state)) throw new Error("双语导出顺序无效。");
      counts[entry.state]++;
      if (entry.state === "missing_transcript") {
        if (entry.transcript !== null || entry.translation !== null) throw new Error("双语导出缺失状态不一致。");
      } else {
        rawClient.result(record, language, entry.transcript);
        if (entry.transcript.sequence !== sequence) throw new Error("双语原文顺序不一致。");
        if (eligibility(entry.transcript.result) !== (entry.state === "completed" ? "pending" : entry.state)) throw new Error("双语导出原文状态不一致。");
        if (entry.state === "completed") {
          await validate(record, language, {sequence, state: "completed", source_transcript_sha256: entry.transcript.result_sha256,
            translation_sha256: entry.translation?.translation_sha256}, entry.translation, entry.transcript, rawClient, signal);
        } else if (entry.translation !== null) throw new Error("双语导出译文状态不一致。");
      }
    }
    if (!payload.counts || states.some(s => payload.counts[s] !== counts[s])) throw new Error("双语导出计数不一致。");
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return payload;
  }
  function recoveryWarning(result) {
    return result.chunks.some(c => c.decode_recovery === "punctuation_split_after_decode_limit")
      ? "译文已分句恢复，请核对术语和句意。" : "";
  }
  return {index, receipt, validate, Queue, labels, eligibility, validateExport, recoveryWarning};
});

"use strict";
((root, factory) => {
  const raw = typeof module === "object" && module.exports ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient;
  const api = factory(raw);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomSummaryClient = api;
})(globalThis, raw => {
  const hash = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  const ends = (count, open = false) => Array.from({length: open ? Math.floor(count / 4) : Math.ceil(count / 4)}, (_, i) => Math.min((i + 1) * 4, count) - 1);
  const recordEnds = record => record.state === "open" && record.live_plan?.summarize_chinese === false ? [] : ends(record.chunk_count, record.state === "open");
  const labels = {missing_transcript: "缺少原文", input_too_large: "原文超出摘要限制", pending: "待生成", completed: "已有摘要"};
  function index(record, language, value) {
    const expected = recordEnds(record);
    if (value?.capture_id !== record.capture_id || value.language !== language || value.chunk_count !== record.chunk_count
      || value.window_chunks !== 4 || !Array.isArray(value.entries) || value.entries.length !== expected.length) throw new Error("摘要进度来源不一致。");
    value.entries.forEach((entry, i) => {
      if (entry.end_sequence !== expected[i] || !Object.hasOwn(labels, entry.state)
        || (["completed", "pending"].includes(entry.state) && !hash(entry.input_sha256))
        || (entry.state === "completed" && !hash(entry.summary_sha256))) throw new Error("摘要进度回执无效。");
    });
    return value;
  }
  function metadata(record, language, value) {
    const source = value?.source, output = value?.output, first = Math.floor(value?.end_sequence / 4) * 4;
    if (value?.capture_id !== record.capture_id || value.requested_language !== language || !recordEnds(record).includes(value.end_sequence)
      || !hash(value.summary_sha256) || source?.policy !== "cited-window-v1" || source.capture_id !== record.capture_id
      || source.requested_language !== language || source.end_sequence !== value.end_sequence
      || !Array.isArray(source.sources) || source.sources.length !== value.end_sequence - first + 1
      || !Array.isArray(source.segments) || source.segments.length > 800
      || !hash(output?.input_sha256) || !hash(output.request_sha256) || typeof output.engine !== "string"
      || typeof output.model_name !== "string" || !Number.isFinite(output.inference_seconds) || output.inference_seconds < 0
      || !Array.isArray(output.draft?.points) || output.draft.points.length > 8) throw new Error("摘要来源回执无效。");
    source.sources.forEach((s, i) => {
      const chunk = record.chunks[first + i];
      if (!chunk || s.sequence !== chunk.sequence || s.audio_sha256 !== chunk.sha256 || !hash(s.transcript_sha256)
        || s.start_sample !== chunk.start_sample || s.sample_count !== chunk.sample_count) throw new Error("摘要音频来源不一致。");
    });
    const ids = new Set(); let chars = 0;
    source.segments.forEach(s => {
      if (!Number.isInteger(s.sequence) || s.sequence < first || s.sequence > value.end_sequence
        || !Number.isInteger(s.segment_index) || s.segment_index < 0 || s.segment_index >= 5000
        || s.id !== `${s.sequence}:${s.segment_index}` || ids.has(s.id)
        || !Number.isFinite(s.start_seconds) || !Number.isFinite(s.end_seconds) || s.start_seconds < 0 || s.end_seconds < s.start_seconds
        || typeof s.text !== "string" || !/[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u.test(s.text)) throw new Error("摘要原句引用无效。");
      ids.add(s.id); chars += Array.from(s.text).length;
    });
    if (chars > 24000 || !!output.draft.points.length !== !!ids.size) throw new Error("摘要内容覆盖无效。");
    output.draft.points.forEach(point => {
      if (typeof point.text !== "string" || !point.text.trim() || Array.from(point.text).length > 500
        || !Array.isArray(point.citations) || !point.citations.length || point.citations.length > 4
        || new Set(point.citations).size !== point.citations.length || point.citations.some(id => !ids.has(id))) throw new Error("摘要引用不存在。");
    });
    return value;
  }
  function verify(record, language, value, receipts) {
    metadata(record, language, value);
    if (receipts.length !== value.source.sources.length) throw new Error("摘要原文不完整。");
    const segments = [];
    receipts.forEach((receipt, i) => {
      raw.result(record, language, receipt); const s = value.source.sources[i];
      if (receipt.sequence !== s.sequence || receipt.result_sha256 !== s.transcript_sha256
        || receipt.result.language !== s.detected_language || !!receipt.result.timestamp_recovery !== s.timestamp_recovery) throw new Error("摘要原文版本已改变。");
      receipt.result.segments.forEach((segment, segment_index) => {
        // Python strip includes NEL/control separators; share the existing notes whitespace helper.
        if (/[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u.test(segment.text)) segments.push({id: `${receipt.sequence}:${segment_index}`,
          sequence: receipt.sequence, segment_index, start_seconds: segment.start_seconds, end_seconds: segment.end_seconds, text: segment.text});
      });
    });
    if (JSON.stringify(segments) !== JSON.stringify(value.source.segments)) throw new Error("摘要原句与完整转录不一致。");
    return value;
  }
  function networkError(error, signal, requestSignal) {
    if (!signal.aborted && (error?.name === "TypeError" || error?.name === "TimeoutError"
      || (requestSignal.aborted && requestSignal.reason?.name === "TimeoutError"))) {
      const failure = new Error("网络连接中断或等待超时；已保存结果保留，请核查进度或重试。");
      failure.networkFailure = true; return failure;
    }
    return error;
  }
  async function request(config, record, path, options, signal, limit = 512 * 1024, milliseconds = (config.summary_timeout_seconds + 30) * 1000) {
    const requestSignal = AbortSignal.any([signal, AbortSignal.timeout(milliseconds)]);
    let response;
    try {
      response = await fetch(`${config.captures_url}/${record.capture_id}${path}`, {...options,
        signal: requestSignal, cache: "no-store", redirect: "error"});
    } catch (error) { throw networkError(error, signal, requestSignal); }
    const kind = /(?:^\/translations|\/translation(?:\?|$))/.test(path) ? "翻译" : /(?:^\/transcripts|\/transcript(?:\?|$))/.test(path) ? "识别" : "摘要";
    if (!response.ok) {
      const message = kind !== "摘要" ? `${kind}请求失败（${response.status}），原文与已保存结果保留，请核查配置或重试。`
        : {409: "摘要来源尚未齐全或已变化，请刷新进度。", 502: "摘要生成或输出核查失败，原文保留，可检查原句后重试。",
          503: "本地摘要服务未配置或不可用。", 504: "摘要生成超时，可重试。", 413: "摘要存储或导出超过限制。"}[response.status] || "摘要读取失败，请刷新核查。";
      const error = new Error(message); error.status = response.status; throw error;
    }
    return readJSON(response, requestSignal, limit, kind,
      error => networkError(error, signal, requestSignal));
  }
  async function readJSON(response, signal, limit, kind, transportError = error => error) {
    if (!response.body || response.headers.get("Content-Type")?.split(";")[0] !== "application/json") throw new Error(`${kind}响应格式无效。`);
    const reader = response.body.getReader(), blocks = []; let bytes = 0, done = false;
    try {
      while (true) {
        let item;
        try { item = await reader.read(); }
        catch (error) { throw transportError(error); }
        if (signal.aborted) throw transportError(signal.reason ?? new DOMException("Aborted", "AbortError"));
        if (item.done) { done = true; break; }
        bytes += item.value.length; if (bytes > limit) throw new Error(`${kind}响应超过读取限制。`); blocks.push(item.value);
      }
    } finally { if (!done) await reader.cancel().catch(() => {}); reader.releaseLock(); }
    return JSON.parse(await new Blob(blocks).text());
  }
  async function checkedSources(config, record, language, value, signal) {
    metadata(record, language, value); const receipts = [];
    for (const source of value.source.sources) receipts.push(await request(config, record,
      `/chunks/${source.sequence}/transcript?language=${language}`, {}, signal, 2 * 1024 * 1024));
    verify(record, language, value, receipts); return receipts;
  }
  async function checked(config, record, language, value, signal) {
    await checkedSources(config, record, language, value, signal); return value;
  }
  class Queue {
    constructor(config, record, language, notify) {
      this.config = config; this.record = structuredClone(record); this.language = language; this.notify = notify;
      this.active = false; this.completed = 0; this.error = ""; this.controller = null;
    }
    cancel() { this.active = false; this.controller?.abort(); }
    async run() {
      if (this.active) return; this.active = true; this.controller = new AbortController(); const owner = this.controller;
      this.notify(this);
      try {
        const progress = index(this.record, this.language, await request(this.config, this.record, `/summaries?language=${this.language}`, {}, owner.signal));
        if (!this.active || owner.signal.aborted) return;
        this.completed = progress.entries.filter(e => e.state === "completed").length;
        for (const entry of progress.entries) {
          if (!this.active || owner.signal.aborted) return;
          if (entry.state !== "pending") continue;
          const value = await request(this.config, this.record, `/summaries/${entry.end_sequence}`, {method: "POST",
            headers: {"Content-Type": "application/json"}, body: JSON.stringify({language: this.language, input_sha256: entry.input_sha256})}, owner.signal);
          if (!this.active || owner.signal.aborted) return;
          if (value.end_sequence !== entry.end_sequence || value.output?.input_sha256 !== entry.input_sha256) throw new Error("摘要窗口顺序不一致。");
          await checked(this.config, this.record, this.language, value, owner.signal);
          if (!this.active || owner.signal.aborted) return;
          this.completed++; this.notify(this);
        }
      } catch (error) { if (!owner.signal.aborted) this.error = error.message; }
      finally { if (this.controller === owner) { this.active = false; this.controller = null; this.notify(this); } }
    }
  }
  function appendEvidenceReview(parent, value) {
    const doc = parent.ownerDocument, cited = new Set(value.output.draft.points.flatMap(p => p.citations));
    const uncited = value.source.segments.filter(s => !cited.has(s.id));
    const note = doc.createElement("p");
    note.textContent = "引用存在不代表原句支持结论；请核对术语、数量关系、条件、否定和不确定性。";
    parent.append(note);
    if (!uncited.length) return;
    const details = doc.createElement("details"), title = doc.createElement("summary");
    title.textContent = `未被摘要引用的原句（${uncited.length} 条）`;
    details.append(title);
    const caution = doc.createElement("p");
    caution.textContent = "未引用不等于遗漏或不重要；展开与摘要对照检查。"; details.append(caution);
    for (const segment of uncited) {
      const quote = doc.createElement("blockquote"); quote.textContent = `${segment.id}: ${segment.text}`;
      details.append(quote);
    }
    parent.append(details);
  }
  return {appendEvidenceReview, ends, labels, index, metadata, verify, request, readJSON, checkedSources, checked, Queue};
});

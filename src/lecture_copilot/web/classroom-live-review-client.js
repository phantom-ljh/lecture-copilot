"use strict";
((root, factory) => {
  const node = typeof module === "object" && module.exports;
  const api = factory(node ? require("./classroom-live-client.js") : root.LectureClassroomLiveClient,
    node ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient,
    node ? require("./classroom-summary-client.js") : root.LectureClassroomSummaryClient,
    node ? require("./classroom-translation-client.js") : root.LectureClassroomTranslationClient);
  if (node) module.exports = api; else root.LectureClassroomLiveReviewClient = api;
})(globalThis, (live, raw, summaries, translations) => {
  class Reader {
    constructor(config, record, notify) {
      live.checkRecord(record, record);
      this.config = config; this.record = structuredClone(record); this.notify = notify;
      this.entries = []; this.mode = "text"; this.indexRecord = null; this.value = null;
      this.active = false; this.error = ""; this.controller = null;
    }
    update(record) { live.checkRecord(this.record, record); this.record = structuredClone(record); }
    cancel() { this.controller?.abort(); this.controller = null; this.active = false; this.notify(this); }
    async run(action) {
      this.cancel(); const owner = new AbortController(); this.controller = owner;
      this.active = true; this.error = ""; this.value = null; this.notify(this);
      const current = () => this.controller === owner && !owner.signal.aborted;
      try { await action(owner.signal, current); }
      catch (error) { if (current()) this.error = error.message || "历史读取失败，请刷新核查。"; }
      finally { if (current()) { this.active = false; this.controller = null; this.notify(this); } }
    }
    async refresh(mode = this.mode) {
      if (!["text", "summary"].includes(mode)) throw new Error("回看类型无效。");
      return this.run(async (signal, current) => {
        this.mode = mode; this.entries = []; this.indexRecord = null; this.notify(this);
        const record = structuredClone(this.record), language = record.live_plan.language;
        const get = path => summaries.request(this.config, record, path, {}, signal, 512 * 1024, 15000);
        let entries;
        if (mode === "summary") {
          entries = live.summaryProgress(record, language, await get(`/summaries?language=${language}`)).entries
            .filter(e => e.state === "completed").map(e => ({...e, key: String(e.end_sequence)}));
        } else {
          const progress = live.rawProgress(record, language, await get(`/transcripts?language=${language}`));
          const translated = record.live_plan.translate_chinese
            ? live.translationProgress(record, language, await get(`/translations?language=${language}`)) : null;
          entries = progress.completed.filter(e => record.state !== "open" || record.chunks[e.sequence].sample_count === 480000).map(e => {
            const translation = translated?.entries[e.sequence] ?? null;
            if (translation && (translation.state === "missing_transcript" || translation.source_transcript_sha256 !== e.result_sha256)) throw new Error("回看原文与译文进度不一致。");
            return {...e, key: String(e.sequence), translation};
          });
        }
        if (!current()) return;
        this.indexRecord = record; this.entries = structuredClone(entries);
      });
    }
    async open(key) {
      const entry = this.entries.find(e => e.key === key);
      if (!entry || !this.indexRecord) throw new Error("请先刷新并选择已保存内容。");
      const record = structuredClone(this.indexRecord), expected = structuredClone(entry), mode = this.mode;
      return this.run(async (signal, current) => {
        const language = record.live_plan.language;
        const get = (path, limit = 512 * 1024) => summaries.request(this.config, record, path, {}, signal, limit, 15000);
        let value;
        if (mode === "summary") {
          const summary = await get(`/summaries/${expected.end_sequence}?language=${language}`);
          if (summary.end_sequence !== expected.end_sequence || summary.summary_sha256 !== expected.summary_sha256
            || summary.output?.input_sha256 !== expected.input_sha256) throw new Error("回看摘要来源不一致。");
          await summaries.checked(this.config, record, language, summary, signal);
          value = {mode, record, summary};
        } else {
          const original = await get(`/chunks/${expected.sequence}/transcript?language=${language}`, 2 * 1024 * 1024);
          raw.result(record, language, original);
          if (original.sequence !== expected.sequence || original.result_sha256 !== expected.result_sha256) throw new Error("回看原文回执不一致。");
          let translation = null;
          if (expected.translation?.state === "completed") {
            translation = await get(`/chunks/${expected.sequence}/translation?language=${language}`);
            await translations.validate(record, language, expected.translation, translation, original, raw, signal);
          }
          value = {mode, record, original, translation, translationState: expected.translation?.state ?? null};
        }
        if (current()) this.value = value;
      });
    }
  }
  return {Reader};
});

"use strict";
((root, factory) => {
  const node = typeof module === "object" && module.exports;
  const api = factory(node ? require("./classroom-live-client.js") : root.LectureClassroomLiveClient,
    node ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient,
    node ? require("./classroom-summary-client.js") : root.LectureClassroomSummaryClient,
    node ? require("./classroom-translation-client.js") : root.LectureClassroomTranslationClient,
    node ? require("./classroom-search-client.js") : root.LectureClassroomSearchClient);
  if (node) module.exports = api; else root.LectureClassroomLiveReviewClient = api;
})(globalThis, (live, raw, summaries, translations, search) => {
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
          entries = progress.completed.filter(e => record.state !== "open" || [160000, 240000, 480000].includes(record.chunks[e.sequence].sample_count)).map(e => {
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
          const originals = await summaries.checkedSources(this.config, record, language, summary, signal);
          value = {mode, record, summary, originals, entry: expected};
        } else {
          const original = await get(`/chunks/${expected.sequence}/transcript?language=${language}`, 2 * 1024 * 1024);
          raw.result(record, language, original);
          if (original.sequence !== expected.sequence || original.result_sha256 !== expected.result_sha256) throw new Error("回看原文回执不一致。");
          let translation = null;
          if (expected.translation?.state === "completed") {
            translation = await get(`/chunks/${expected.sequence}/translation?language=${language}`);
            await translations.validate(record, language, expected.translation, translation, original, raw, signal);
          }
          value = {mode, record, original, translation, translationState: expected.translation?.state ?? null, entry: expected};
        }
        if (current()) this.value = value;
      });
    }
  }
  function playback(value, sequence, segmentIndex = null) {
    const record = value?.record, chunk = record?.chunks?.[sequence];
    if (!Number.isInteger(sequence) || sequence < 0 || !chunk) throw new Error("回听音频来源无效。");
    let segment = null;
    if (value.mode === "text") {
      const original = value.original;
      // Reader.open already validated the full receipt; avoid rescanning every segment per button.
      if (original.capture_id !== record.capture_id || original.sequence !== sequence
        || original.start_sample !== chunk.start_sample || original.sample_count !== chunk.sample_count
        || original.result.source.sha256 !== chunk.sha256) throw new Error("回听原文音频段不一致。");
      if (segmentIndex !== null) segment = original.result.segments[segmentIndex];
    } else if (value.mode === "summary" && segmentIndex !== null) {
      const source = value.summary.source.sources.find(s => s.sequence === sequence);
      if (!source || source.audio_sha256 !== chunk.sha256 || source.start_sample !== chunk.start_sample
        || source.sample_count !== chunk.sample_count) throw new Error("回听摘要音频来源不一致。");
      segment = value.summary.source.segments.find(s => s.sequence === sequence && s.segment_index === segmentIndex);
    } else throw new Error("回听类型无效。");
    if (segmentIndex !== null && (!Number.isInteger(segmentIndex) || segmentIndex < 0 || !segment)) throw new Error("回听原句来源无效。");
    const seconds = segment?.start_seconds ?? 0;
    if (!Number.isFinite(seconds) || seconds < 0 || (segment && (!Number.isFinite(segment.end_seconds)
      || segment.end_seconds < seconds))) throw new Error("回听时间无效。");
    // Native ASR can retain timestamps up to one second beyond audio; do not clamp them.
    if (seconds > chunk.sample_count / 16000) return null;
    return {capture_id: record.capture_id, sequence, seconds, audio_sha256: chunk.sha256};
  }
  function checkRange(record, range) {
    if (range !== null && (!Number.isFinite(range?.start_seconds) || !Number.isFinite(range?.end_seconds)
      || range.start_seconds < 0 || range.start_seconds >= range.end_seconds
      || range.end_seconds > record.total_samples / 16000)) throw new Error("请选择已刷新保存范围内的有效课堂时间。");
  }
  function historyEntries(record, mode, entries, range = null) {
    if (!["text", "summary"].includes(mode)) throw new Error("回看类型无效。");
    checkRange(record, range);
    return entries.filter(entry => {
      const end = mode === "text" ? entry.sequence : entry.end_sequence;
      const start = mode === "text" ? end : Math.floor(end / 4) * 4;
      const first = record.chunks[start], last = record.chunks[end];
      if (!Number.isInteger(end) || !first || !last) throw new Error("回看筛选来源无效。");
      return search.overlap(first.start_sample / 16000, (last.start_sample + last.sample_count) / 16000, range);
    });
  }
  function segmentMatches(value, query = "", range = null) {
    if (value?.mode !== "text" || typeof query !== "string") throw new Error("请选择已核验的原文段进行查找。");
    query = search.clean(query);
    if (Array.from(query).length > 120) throw new Error("段内关键词最多 120 个字符，分页位置须有效。");
    checkRange(value.record, range);
    const original = value.original, needle = search.key(query), base = original.start_sample / 16000;
    const matches = original.result.segments.map((segment, segment_index) => ({segment, segment_index}))
      .filter(({segment}) => search.key(segment.text).includes(needle)
        && search.overlap(base + segment.start_seconds, base + segment.end_seconds, range));
    return {query, total: matches.length, hits: matches};
  }
  function segmentPage(value, query = "", range = null, offset = 0) {
    if (!Number.isInteger(offset) || offset < 0 || offset > 5000) throw new Error("段内关键词最多 120 个字符，分页位置须有效。");
    const matches = segmentMatches(value, query, range);
    return {...matches, offset, hits: matches.hits.slice(offset, offset + 50)};
  }
  return {Reader, playback, historyEntries, segmentPage, segmentMatches};
});

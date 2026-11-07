"use strict";
((root, factory) => {
  const node = typeof module === "object" && module.exports;
  const api = factory(node ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient,
    node ? require("./classroom-summary-client.js") : root.LectureClassroomSummaryClient,
    node ? require("./classroom-translation-client.js") : root.LectureClassroomTranslationClient);
  if (node) module.exports = api; else root.LectureClassroomLiveClient = api;
})(globalThis, (raw, summaries, translations) => {
  function checkRecord(reference, value) {
    if (value?.capture_id !== reference.capture_id || value.live_plan?.policy !== "committed-live-v1"
      || !["en", "zh", "auto"].includes(value.live_plan.language)
      || (value.live_plan.translate_chinese !== undefined && typeof value.live_plan.translate_chinese !== "boolean")
      || (value.live_plan.summarize_chinese !== undefined && typeof value.live_plan.summarize_chinese !== "boolean")
      || (value.live_plan.translate_chinese && value.live_plan.language === "zh") || value.sample_rate !== 16000
      || !["open", "completed", "interrupted"].includes(value.state) || !Array.isArray(value.chunks)
      || value.chunk_count !== value.chunks.length || value.chunk_count < reference.chunk_count || value.chunk_count > 720
      || JSON.stringify(value.live_plan) !== JSON.stringify(reference.live_plan)
      || JSON.stringify(value.decoding_hints ?? null) !== JSON.stringify(reference.decoding_hints ?? null)) throw new Error("自动处理录制配置已变化。");
    let total = 0;
    value.chunks.forEach((chunk, i) => {
      if (chunk.sequence !== i || chunk.start_sample !== total || !Number.isInteger(chunk.sample_count) || chunk.sample_count <= 0
        || chunk.sample_count > 480000 || chunk.size_bytes !== 44 + chunk.sample_count * 2 || !/^[a-f0-9]{64}$/.test(chunk.sha256)
        || (reference.chunks[i] && JSON.stringify(reference.chunks[i]) !== JSON.stringify(chunk))) throw new Error("自动处理音频来源已变化。");
      total += chunk.sample_count;
    });
    if (total !== value.total_samples || total > 115200000 || (reference.state !== "open" && JSON.stringify(value) !== JSON.stringify(reference))) throw new Error("自动处理录制回执不一致。");
    return value;
  }
  function rawProgress(record, language, value) {
    if (!Number.isInteger(value?.chunk_count) || value.chunk_count < record.chunk_count || value.chunk_count > 720
      || !Array.isArray(value.completed)) throw new Error("自动识别进度无效。");
    let previous = -1;
    for (const item of value.completed) {
      if (!Number.isInteger(item.sequence) || item.sequence <= previous || item.sequence >= value.chunk_count) throw new Error("自动识别顺序无效。");
      previous = item.sequence;
    }
    // Another append may have committed after our acknowledged capture snapshot.
    return raw.index(record, language, {...value, chunk_count: record.chunk_count,
      completed: value.completed.filter(item => item.sequence < record.chunk_count)});
  }
  function summaryProgress(record, language, value) {
    if (!Number.isInteger(value?.chunk_count) || value.chunk_count < record.chunk_count || value.chunk_count > 720
      || !Array.isArray(value.entries)) throw new Error("自动摘要进度无效。");
    let previous = -1;
    for (const item of value.entries) {
      if (!Number.isInteger(item.end_sequence) || item.end_sequence <= previous || item.end_sequence >= value.chunk_count) throw new Error("自动摘要顺序无效。");
      previous = item.end_sequence;
    }
    const ends = summaries.ends(record.chunk_count, record.state === "open");
    return summaries.index(record, language, {...value, chunk_count: record.chunk_count,
      entries: value.entries.filter(item => ends.includes(item.end_sequence))});
  }
  function translationProgress(record, language, value) {
    if (!Number.isInteger(value?.chunk_count) || value.chunk_count < record.chunk_count || value.chunk_count > 720) throw new Error("自动翻译进度无效。");
    translations.index({...record, chunk_count: value.chunk_count}, language, value);
    return translations.index(record, language, {...value, chunk_count: record.chunk_count,
      entries: value.entries.slice(0, record.chunk_count)});
  }
  function captionProgress(record, language, value, needsTranslation) {
    if (value?.schema_version !== "1" || value.capture_id !== record.capture_id
      || value.language !== language || (!needsTranslation && value.translations !== null))
      throw new Error("合并字幕进度来源不一致。");
    const transcripts = rawProgress(record, language, value.transcripts);
    let translated = null;
    if (needsTranslation) {
      if (value.translations?.chunk_count !== value.transcripts.chunk_count)
        throw new Error("合并字幕进度快照不一致。");
      translated = translationProgress(record, language, value.translations);
      const sources = new Map(transcripts.completed.map(e => [e.sequence, e.result_sha256]));
      for (const entry of translated.entries) {
        if (entry.source_transcript_sha256 !== (sources.get(entry.sequence) ?? null)
          || (entry.state === "missing_transcript") !== !sources.has(entry.sequence))
          throw new Error("合并字幕进度原文绑定不一致。");
      }
    }
    return {transcripts, translations: translated};
  }
  // Counts audio duration waiting at each stage, not wall-clock subtitle latency.
  function queueStats(record, recognized, translated) {
    const ready = record.chunks.filter(c => record.state !== "open" || [160000, 240000, 480000].includes(c.sample_count));
    const waitingRaw = ready.filter(c => !recognized.has(c.sequence));
    const waitingTranslation = record.live_plan.translate_chinese
      ? ready.filter(c => recognized.has(c.sequence) && !translated.has(c.sequence)) : [];
    const seconds = chunks => chunks.reduce((n, c) => n + c.sample_count, 0) / record.sample_rate;
    return {asr_chunks: waitingRaw.length, asr_audio_seconds: seconds(waitingRaw),
      translation_chunks: waitingTranslation.length, translation_audio_seconds: seconds(waitingTranslation)};
  }
  function queueTrend(samples) {
    if (samples.length < 3) return "insufficient";
    if (samples[0] < samples[1] && samples[1] < samples[2]) return "growing";
    if (samples[0] > samples[1] && samples[1] > samples[2]) return "shrinking";
    return "steady_or_mixed";
  }
  class TimingLog {
    constructor(clock = () => performance.now()) {
      this.clock = clock; this.recent = [];
      this.counts = {completed: 0, failed: 0, cancelled: 0};
    }
    async measure(stage, sequence, audioSeconds, owner, action) {
      const started = this.clock(); let outcome = "failed";
      try {
        const result = await action();
        outcome = owner.signal.aborted ? "cancelled" : result ? "completed" : "failed";
        return result;
      } finally {
        if (owner.signal.aborted) outcome = "cancelled";
        const seconds = Math.max(0, (this.clock() - started) / 1000);
        this.counts[outcome]++;
        this.recent.push({stage, sequence, audio_seconds: audioSeconds,
          wait_seconds: Number.isFinite(seconds) ? seconds : null, outcome});
        if (this.recent.length > 32) this.recent.shift();
      }
    }
    snapshot() {
      let pair = null;
      for (const translation of [...this.recent].reverse()) {
        if (translation.stage !== "translation" || translation.outcome !== "completed") continue;
        const asr = [...this.recent].reverse().find(e => e.stage === "asr" && e.sequence === translation.sequence
          && e.outcome === "completed" && e.audio_seconds === translation.audio_seconds);
        if (asr && asr.wait_seconds !== null && translation.wait_seconds !== null) {
          pair = {sequence: asr.sequence, audio_seconds: asr.audio_seconds,
            asr_wait_seconds: asr.wait_seconds, translation_wait_seconds: translation.wait_seconds,
            request_wait_seconds: asr.wait_seconds + translation.wait_seconds}; break;
        }
      }
      return structuredClone({counts: this.counts, recent: this.recent, latest_pair: pair});
    }
  }
  // Observe only newly acknowledged chunks, never invent start times for history.
  // Includes queueing/recovery and validation; excludes microphone/save latency.
  class CaptionWaitLog {
    constructor(clock = () => performance.now()) {
      this.clock = clock; this.observed = new Map();
      this.stages = {asr: {count: 0, total: 0, max: 0, recent: []},
        translation: {count: 0, total: 0, max: 0, recent: []}};
    }
    observe(sequence) {
      if (!this.observed.has(sequence) && this.observed.size < 720)
        this.observed.set(sequence, {started: this.clock(), finished: new Set()});
    }
    complete(stage, sequence) {
      const item = this.observed.get(sequence), stats = this.stages[stage];
      if (!item || !stats || item.finished.has(stage)) return;
      const seconds = Math.max(0, (this.clock() - item.started) / 1000);
      if (!Number.isFinite(seconds)) return;
      item.finished.add(stage); stats.count++; stats.total += seconds;
      stats.max = Math.max(stats.max, seconds); stats.recent.push({sequence, wait_seconds: seconds});
      if (stats.recent.length > 32) stats.recent.shift();
    }
    snapshot() {
      const stages = {};
      for (const [stage, stats] of Object.entries(this.stages)) {
        const sorted = stats.recent.map(e => e.wait_seconds).sort((a, b) => a - b);
        stages[stage] = {count: stats.count, mean_seconds: stats.count ? stats.total / stats.count : null,
          max_seconds: stats.count ? stats.max : null,
          recent_p95_seconds: sorted.length ? sorted[Math.ceil(sorted.length * 0.95) - 1] : null,
          recent: stats.recent};
      }
      return structuredClone({scope: "new_chunk_acknowledgement_to_validated_result",
        observed_chunks: this.observed.size, stages});
    }
  }
  class Pipeline {
    #translationSource = null;
    constructor(config, record, notify, clock, options = {}) {
      checkRecord(record, record);
      this.config = config; this.record = structuredClone(record); this.language = record.live_plan.language; this.notify = notify;
      this.timings = new TimingLog(clock); this.captionWaits = new CaptionWaitLog(clock); this.queueObservations = [];
      this.overlapTranslation = options.overlapTranslation === true && record.live_plan.translate_chinese === true;
      this.recoveries = 0; this.recoverable = false; this.networkFailure = false; this.recoveryTimer = null;
      this.networkRecoveries = 0; this.networkRecoveryAttempts = 0;
      this.translationBusy = false; this.busyTimer = null; this.busyResponses = 0; this.busyRecoveries = 0;
      this.recognized = new Set(); this.translationFinished = new Set();
      this.enabled = true; this.running = false; this.failed = false; this.error = ""; this.stageErrors = {}; this.closed = false;
      this.transcripts = 0; this.latestTranscript = null; this.translations = 0; this.translationSkipped = 0; this.latestTranslation = null; this.summaryCount = 0; this.latest = null; this.controller = null; this.dirty = false;
    }
    report() {
      return {schema_version: "1", scope: "browser_session_request_wait_only",
        scheduling_policy: this.overlapTranslation ? "bounded-asr-translation-overlap" : "serial",
        includes_private_content: false, wall_clock_endurance_verified: false,
        captured_audio_seconds: this.record.total_samples / this.record.sample_rate,
        capture_state: this.record.state, processing_active: this.running,
        processing_failed: this.failed, paused_stages: Object.keys(this.stageErrors),
        translation_busy_responses: this.busyResponses, automatic_busy_recoveries: this.busyRecoveries,
        translation_recovery_scheduled: this.busyTimer !== null,
        automatic_recoveries: this.recoveries,
        automatic_network_recoveries: this.networkRecoveries,
        consecutive_network_recoveries: this.networkRecoveryAttempts,
        queue: queueStats(this.record, this.recognized, this.translationFinished),
        queue_observations_audio_seconds: [...this.queueObservations], queue_trend: queueTrend(this.queueObservations),
        timings: this.timings.snapshot(), caption_waits: this.captionWaits.snapshot(),
        note: "timings 为请求等待；caption_waits 为新片段确认保存至结果核验，含排队和同页恢复。均不含采集、保存前等待和绘制，不是完整字幕端到端延迟。"};
    }
    update(record) {
      checkRecord(this.record, record); const changed = JSON.stringify(record) !== JSON.stringify(this.record);
      const grew = record.chunk_count > this.record.chunk_count;
      for (const chunk of record.chunks.slice(this.record.chunk_count)) this.captionWaits.observe(chunk.sequence);
      this.record = structuredClone(record);
      if (grew && record.state === "open" && [160000, 240000, 480000].includes(record.chunks.at(-1).sample_count)) {
        const queue = queueStats(record, this.recognized, this.translationFinished);
        this.queueObservations.push(queue.asr_audio_seconds + queue.translation_audio_seconds);
        if (this.queueObservations.length > 3) this.queueObservations.shift();
      }
      // A newly committed audio segment paces recovery; always reread saved progress.
      // Never retry malformed receipts, cancellation, or an unchanged snapshot.
      if (grew && this.enabled && !this.running && this.recoveryAvailable()
        && (this.recoverable || (!this.failed && Object.keys(this.stageErrors).some(stage => stage !== "translation" || !this.translationBusy)))) {
        this.countRecovery(); this.recoverable = false;
        clearTimeout(this.recoveryTimer); this.recoveryTimer = null; this.networkFailure = false;
        this.failed = false; this.error = "";
        this.stageErrors = this.translationBusy ? {translation: this.stageErrors.translation} : {};
      }
      if (changed) this.dirty = true;
      if (changed) this.wakePump?.();
      this.notify(this);
      if (this.enabled && !this.failed && (!this.running && (changed || this.dirty))) void this.pump();
    }
    cancel() { clearTimeout(this.busyTimer); this.busyTimer = null; clearTimeout(this.recoveryTimer); this.recoveryTimer = null; this.networkFailure = false; this.enabled = false; this.dirty = false; this.controller?.abort(); this.wakePump?.(); this.notify(this); }
    retry() { if (this.running) return; clearTimeout(this.busyTimer); this.busyTimer = null; this.translationBusy = false; this.busyRecoveries = 0; clearTimeout(this.recoveryTimer); this.recoveryTimer = null; this.networkFailure = false; this.recoverable = false; this.recoveries = 0; this.networkRecoveries = 0; this.networkRecoveryAttempts = 0; this.failed = false; this.error = ""; this.stageErrors = {}; this.enabled = true; this.dirty = true; return this.pump(); }
    recoveryAvailable() {
      return this.networkFailure ? this.networkRecoveryAttempts < 2 : this.recoveries - this.networkRecoveries < 2;
    }
    countRecovery() {
      this.recoveries++;
      if (this.networkFailure) { this.networkRecoveries++; this.networkRecoveryAttempts++; }
    }
    scheduleNetworkRecovery() {
      if (this.recoveryTimer !== null || this.running || !this.enabled || !this.failed
        || !this.networkFailure || !this.recoveryAvailable()) return;
      this.recoveryTimer = setTimeout(() => {
        this.recoveryTimer = null;
        if (!this.enabled || this.running || !this.failed || !this.networkFailure || !this.recoveryAvailable()) return;
        this.countRecovery(); this.recoverable = false; this.networkFailure = false;
        this.failed = false; this.error = "";
        this.stageErrors = this.translationBusy ? {translation: this.stageErrors.translation} : {}; this.dirty = true;
        void this.pump(); // Always reread saved progress; never blindly repeat a lost POST.
      }, 1000 * 2 ** this.networkRecoveryAttempts);
    }
    scheduleBusyRecovery() {
      if (this.busyTimer !== null || this.running || !this.enabled || this.failed
          || !this.translationBusy || this.busyRecoveries >= 2) return;
      this.busyTimer = setTimeout(() => {
        this.busyTimer = null;
        if (!this.enabled || this.failed || !this.translationBusy || this.busyRecoveries >= 2) return;
        // A new pump will schedule again after its current work is joined.
        if (this.running) return;
        this.busyRecoveries++; this.translationBusy = false;
        delete this.stageErrors.translation; this.closed = false; this.dirty = true;
        void this.pump(); // Read progress first; another client may have saved the result.
      }, 1000 * 2 ** this.busyRecoveries);
      this.notify(this);
    }
    pause(error, owner) {
      if (owner.signal.aborted || !this.enabled) return;
      this.networkFailure = error.networkFailure === true;
      this.recoverable = this.networkFailure || [502, 503, 504].includes(error.status); this.failed = true;
      this.error = error.name === "TimeoutError" ? "处理等待超时；服务端当前任务可能继续保存，重试将先读取已保存进度。" : error.message || "自动处理失败。";
      if (this.networkFailure && this.recoveryAvailable()) this.error = "网络波动，稍后自动核查已保存进度。";
      owner.abort(); this.notify(this);
    }
    async generate(stage, record, path, options, owner, limit, milliseconds) {
      try { return await summaries.request(this.config, record, path, options, owner.signal, limit, milliseconds); }
      catch (error) {
        if (!owner.signal.aborted && this.enabled && error.status === 429 && stage === "translation") {
          this.busyResponses++; this.translationBusy = true;
          this.stageErrors.translation = this.busyRecoveries < 2
            ? "翻译服务繁忙，原文识别继续；稍后核查已保存进度并尝试恢复。"
            : "翻译服务持续繁忙，自动恢复次数已用完；原文识别继续，可手动重试。";
          this.dirty = true; this.notify(this); return null;
        }
        if (!owner.signal.aborted && this.enabled && [502, 503, 504].includes(error.status)) {
          this.stageErrors[stage] = error.message; this.dirty = true; this.notify(this); return null;
        }
        throw error;
      }
    }
    async checkedTranslation(record, entry, owner, create = false) {
      const cached = create && this.#translationSource?.sequence === entry.sequence
        && this.#translationSource.result_sha256 === entry.source_transcript_sha256;
      const original = cached ? structuredClone(this.#translationSource)
        : await summaries.request(this.config, record, `/chunks/${entry.sequence}/transcript?language=${this.language}`, {}, owner.signal, 2 * 1024 * 1024);
      if (!this.enabled || owner.signal.aborted) return null;
      raw.result(record, this.language, original);
      if (original.sequence !== entry.sequence || original.result_sha256 !== entry.source_transcript_sha256
        || translations.eligibility(original.result) !== "pending") throw new Error("自动翻译原文来源不一致。");
      const options = create ? {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({language: this.language, source_transcript_sha256: entry.source_transcript_sha256})} : {};
      const path = `/chunks/${entry.sequence}/translation${create ? "" : `?language=${this.language}`}`;
      const value = create ? await this.generate("translation", record, path, options, owner, 512 * 1024, (this.config.translation_timeout_seconds + 90) * 1000)
        : await summaries.request(this.config, record, path, options, owner.signal, 512 * 1024, (this.config.translation_timeout_seconds + 90) * 1000);
      if (!value) return null;
      if (!this.enabled || owner.signal.aborted) return null;
      await translations.validate(record, this.language, entry, value, original, raw, owner.signal);
      return !this.enabled || owner.signal.aborted ? null : {value, original};
    }
    async pump() {
      if (this.running || !this.enabled || this.failed) return;
      this.running = true; this.controller = new AbortController(); const owner = this.controller; this.notify(this);
      // One translation and one summary may belong to this pump. Join both
      // before retry/new ownership; a slow optional summary must not hold up
      // newly saved audio. This bounds requests, not server CPU consumption.
      let flight = null, summaryFlight = null;
      const joinTranslation = async () => {
        if (!flight) return;
        const task = flight; await task.promise; flight = null;
        if (task.error) throw task.error;
      };
      const joinSummary = async () => {
        if (!summaryFlight) return;
        const task = summaryFlight; await task.promise; summaryFlight = null;
        if (task.error) throw task.error;
      };
      try {
        do {
          if (flight?.settled) await joinTranslation();
          if (summaryFlight?.settled) await joinSummary();
          this.dirty = false; const record = structuredClone(this.record);
          const needsTranslation = Boolean(record.live_plan.translate_chinese && !this.stageErrors.translation && !flight);
          let combined = null;
          if (this.config.caption_progress_available === true) {
            combined = await summaries.request(this.config, record,
              `/progress?language=${this.language}&include_translation=${needsTranslation}`, {}, owner.signal,
              512 * 1024, 15000);
            if (!this.enabled || owner.signal.aborted) return;
            combined = captionProgress(record, this.language, combined, needsTranslation);
          }
          const progress = combined ? combined.transcripts : rawProgress(record, this.language,
            await summaries.request(this.config, record, `/transcripts?language=${this.language}`, {}, owner.signal));
          if (!this.enabled || owner.signal.aborted) return;
          const completed = new Set(progress.completed.map(item => item.sequence)); this.transcripts = completed.size; this.recognized = completed;
          const ready = record.chunks.filter(chunk => record.state !== "open" || [160000, 240000, 480000].includes(chunk.sample_count));
          const lastRaw = progress.completed.filter(e => ready.some(c => c.sequence === e.sequence)).at(-1);
          if (lastRaw && (!this.latestTranscript || this.latestTranscript.sequence !== lastRaw.sequence
            || this.latestTranscript.result_sha256 !== lastRaw.result_sha256)) {
            const value = await summaries.request(this.config, record, `/chunks/${lastRaw.sequence}/transcript?language=${this.language}`, {}, owner.signal, 2 * 1024 * 1024);
            if (!this.enabled || owner.signal.aborted) return;
            raw.result(record, this.language, value);
            if (value.sequence !== lastRaw.sequence || value.result_sha256 !== lastRaw.result_sha256) throw new Error("已保存自动原文回执不一致。");
            this.#translationSource = structuredClone(value);
            this.latestTranscript = value; this.captionWaits.complete("asr", value.sequence); this.notify(this);
          }
          let translated = null;
          if (needsTranslation) {
            translated = combined ? combined.translations : translationProgress(record, this.language,
              await summaries.request(this.config, record, `/translations?language=${this.language}`, {}, owner.signal));
            if (!this.enabled || owner.signal.aborted) return;
            this.translations = translated.entries.filter(e => e.state === "completed").length;
            this.translationFinished = new Set(translated.entries.filter(e =>
              ["completed", "empty", "unsupported_text", "unsupported_language"].includes(e.state)).map(e => e.sequence));
            this.translationSkipped = translated.entries.filter(e => ["empty", "unsupported_text", "unsupported_language"].includes(e.state)).length;
            const next = translated.entries.find(e => e.state === "pending" && ready.some(c => c.sequence === e.sequence));
            if (next) {
              const translate = async () => {
                const checked = await this.timings.measure("translation", next.sequence,
                  record.chunks[next.sequence].sample_count / record.sample_rate, owner,
                  () => this.checkedTranslation(record, next, owner, true));
                if (!checked) return false;
                this.latestTranslation = checked; this.captionWaits.complete("translation", next.sequence); this.translationFinished.add(next.sequence);
                this.translations++; this.dirty = true; this.notify(this); return true;
              };
              if (this.overlapTranslation) {
                const task = {settled: false, error: null, promise: null};
                task.promise = translate().then(() => { task.settled = true; this.wakePump?.(); }, error => {
                  task.error = error; task.settled = true; this.pause(error, owner); this.wakePump?.();
                });
                flight = task;
              } else {
                if (!await translate()) { if (this.stageErrors.translation) continue; return; }
                continue;
              }
            }
          }
          const missing = ready.find(chunk => !completed.has(chunk.sequence));
          if (missing) {
            const value = await this.timings.measure("asr", missing.sequence,
              missing.sample_count / record.sample_rate, owner, async () => {
                const result = await summaries.request(this.config, record, `/chunks/${missing.sequence}/transcript`, {method: "POST",
                  headers: {"Content-Type": "application/json"}, body: JSON.stringify({language: this.language})}, owner.signal,
                  2 * 1024 * 1024, (this.config.asr_timeout_seconds + 90) * 1000);
                if (!this.enabled || owner.signal.aborted) return null;
                raw.result(record, this.language, result);
                if (result.sequence !== missing.sequence) throw new Error("自动识别音频段顺序不一致。");
                return result;
              });
            if (!value) return;
            this.#translationSource = structuredClone(value);
            this.latestTranscript = value; this.captionWaits.complete("asr", missing.sequence); this.recognized.add(missing.sequence); this.transcripts++; this.dirty = true; this.notify(this); continue;
          }
          // Wake for newly saved audio even while the current translation waits.
          // A single resolver avoids polling and accumulating promise listeners.
          if (flight) {
            if (!this.dirty && !flight.settled) {
              await new Promise(resolve => { this.wakePump = resolve; });
              this.wakePump = null;
            }
            if (flight.settled) await joinTranslation();
            if (!this.enabled || owner.signal.aborted) return;
            this.dirty = true; continue;
          }
          // Captions above keep draining while the current summary runs.
          // Wake on new audio or completion; do not poll or launch another window.
          if (summaryFlight) {
            if (!this.dirty && !summaryFlight.settled) {
              await new Promise(resolve => { this.wakePump = resolve; });
              this.wakePump = null;
            }
            if (summaryFlight.settled) await joinSummary();
            if (!this.enabled || owner.signal.aborted) return;
            this.dirty = true; continue;
          }
          const snapshot = record.live_plan.summarize_chinese === false || this.stageErrors.summary ? {entries: []}
            : summaryProgress(record, this.language, await summaries.request(this.config, record, `/summaries?language=${this.language}`, {}, owner.signal));
          if (!this.enabled || owner.signal.aborted) return;
          if (!this.stageErrors.summary) this.summaryCount = snapshot.entries.filter(e => e.state === "completed").length;
          // Summaries run only after ready subtitles drain; they never precede a known backlog.
          if (this.dirty) continue; // A save received during metadata retrieval takes priority.
          const pending = snapshot.entries.find(e => e.state === "pending");
          if (pending) {
            const summarize = async () => {
              const value = await this.generate("summary", record, `/summaries/${pending.end_sequence}`, {method: "POST",
                headers: {"Content-Type": "application/json"}, body: JSON.stringify({language: this.language, input_sha256: pending.input_sha256})}, owner);
              if (!value || !this.enabled || owner.signal.aborted) return;
              if (value.end_sequence !== pending.end_sequence || value.output?.input_sha256 !== pending.input_sha256) throw new Error("自动摘要来源不一致。");
              await summaries.checked(this.config, record, this.language, value, owner.signal);
              if (!this.enabled || owner.signal.aborted) return;
              this.latest = value; this.summaryCount++; this.dirty = true; this.notify(this);
            };
            const task = {settled: false, error: null, promise: null};
            task.promise = summarize().then(() => { task.settled = true; this.wakePump?.(); }, error => {
              task.error = error; task.settled = true; this.pause(error, owner); this.wakePump?.();
            });
            summaryFlight = task; this.dirty = true; continue;
          }
          if (snapshot.entries.some(e => e.state === "completed")) {
            const last = snapshot.entries.filter(e => e.state === "completed").at(-1);
            if (!this.latest || this.latest.end_sequence !== last.end_sequence || this.latest.summary_sha256 !== last.summary_sha256) {
              const value = await summaries.request(this.config, record, `/summaries/${last.end_sequence}?language=${this.language}`, {}, owner.signal);
              if (value.summary_sha256 !== last.summary_sha256 || value.output?.input_sha256 !== last.input_sha256 || value.end_sequence !== last.end_sequence) throw new Error("已保存自动摘要回执不一致。");
              await summaries.checked(this.config, record, this.language, value, owner.signal);
              if (!this.enabled || owner.signal.aborted) return;
              this.latest = value;
            }
          }
          if (translated) {
            const last = translated.entries.filter(e => e.state === "completed").at(-1);
            if (last && (!this.latestTranslation || this.latestTranslation.value.sequence !== last.sequence
              || this.latestTranslation.value.translation_sha256 !== last.translation_sha256)) {
              const checked = await this.checkedTranslation(record, last, owner);
              if (!checked) return;
              this.latestTranslation = checked; this.captionWaits.complete("translation", last.sequence);
            }
          }
          this.skipped = snapshot.entries.filter(e => e.state === "input_too_large").length;
          this.closed = record.state !== "open" && !this.dirty && !Object.keys(this.stageErrors).length;
          this.notify(this);
        } while (this.dirty && this.enabled && !owner.signal.aborted);
        // Renew only after the full pump succeeds, including receipt validation.
        // A successful fetch/header alone must not rearm a persistent outage loop.
        if (this.enabled && !owner.signal.aborted && !this.failed) this.networkRecoveryAttempts = 0;
      } catch (error) {
        this.pause(error, owner);
      } finally {
        if (flight) await flight.promise;
        if (summaryFlight) await summaryFlight.promise;
        if (this.controller === owner) { this.running = false; this.controller = null; this.wakePump = null; this.notify(this); }
        this.scheduleNetworkRecovery();
        this.scheduleBusyRecovery();
        // Handles an update arriving between idle notification and finally.
        if (this.dirty && this.enabled && !this.failed) void this.pump();
      }
    }
  }
  return {checkRecord, rawProgress, summaryProgress, translationProgress, captionProgress, queueStats, queueTrend, TimingLog, CaptionWaitLog, Pipeline};
});

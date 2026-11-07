"use strict";
(() => {
  class LiveTranslation {
    constructor(options) {
      this.options = options; this.active = true; this.paused = false; this.busy = false;
      this.previewsEnded = false; this.latest = null; this.pending = null; this.current = null;
      this.history = {schema_version: "1", mode: "periodic-caption-translation", cancelled: false, stop_reason: null, entries: []};
    }
    state() {
      this.options.onState?.({active: this.active, busy: this.busy, paused: this.paused});
    }
    discardPending(reason, status = "skipped") {
      if (this.pending) {
        this.pending.entry.status = status; this.pending.entry.reason = reason; this.pending = null;
      }
    }
    offer(revision) {
      if (!this.active || !Number.isInteger(revision.sequence) || revision.sequence < 1
          || this.history.entries.some(e => e.source_revision_sequence === revision.sequence)) return;
      if (this.history.entries.length >= 80) { this.pause("翻译版本达到上限。结束后可手动翻译完整转录。"); return; }
      this.discardPending("superseded");
      const entry = {source_revision_sequence: revision.sequence, kind: revision.kind, status: "pending",
        translation: null, reason: null, completed_at: null};
      this.history.entries.push(entry); this.latest = revision.sequence;
      const text = revision.result.raw_text;
      const reason = this.paused ? "paused" : this.previewsEnded && revision.kind !== "final" ? "recording-ended"
        : revision.result.language !== "en" ? "unsupported-language" : !text?.trim() ? "empty-source"
        : text.length > 6000 ? "source-too-long" : null;
      if (reason) {
        this.options.onClear();
        entry.status = "skipped"; entry.reason = reason;
        this.options.onStatus({paused: "自动翻译已暂停；结束后可手动翻译完整转录。",
          "recording-ended": "等待完整录音的英文转录…", "unsupported-language": "当前字幕非英文，未提交翻译。",
          "empty-source": "当前字幕无语音，未提交翻译。", "source-too-long": "当前原文超过 6000 字符，未提交翻译。"}[reason]);
        return;
      }
      // One request in flight; replace the single pending source without aborting the worker.
      this.pending = {revision: structuredClone(revision), entry};
      if (this.busy) this.options.onStatus("正在翻译，完成后处理最新字幕…");
      this.drain();
    }
    async drain() {
      if (!this.active || this.paused || this.busy || !this.pending) return;
      const task = this.pending; this.pending = null; this.current = task; this.busy = true;
      task.controller = new AbortController(); task.entry.status = "running"; this.state();
      this.options.onStatus(task.revision.kind === "final" ? "正在翻译完整录音转录…" : "正在翻译暂定字幕…");
      const timer = setTimeout(() => task.controller.abort(), (this.options.timeout + 10) * 1000);
      try {
        const translated = await this.options.translate(task.revision.result.raw_text, task.controller.signal);
        if (!this.active) return;
        if (task.controller.signal.aborted) throw new DOMException("Aborted", "AbortError");
        task.entry.status = "succeeded"; task.entry.translation = translated;
        task.entry.completed_at = new Date().toISOString();
        if (!this.paused && (this.latest === task.revision.sequence
            || (!this.previewsEnded && this.pending && task.revision.kind === "preview"))) {
          this.options.onResult(translated, task.revision);
          this.options.onStatus(task.revision.kind === "final" ? "完整录音中文翻译完成，请对照原文核查。"
            : this.latest === task.revision.sequence
              ? "暂定中文已更新，可能被后续窗口替换。请核查原文。"
              : "已显示上一窗口中文及对应原文，正在追赶最新字幕…" );
        }
      } catch (error) {
        if (!this.active) return;
        task.entry.status = "failed"; task.entry.reason = task.controller.signal.aborted ? "timeout" : "translation-failed";
        task.entry.completed_at = new Date().toISOString();
        this.pause(`${task.controller.signal.aborted ? "翻译等待超时。" : error.message || "翻译失败。"} 自动翻译已暂停，英文字幕与录音继续；结束后可手动重试。`);
      } finally {
        clearTimeout(timer); this.busy = false; this.current = null;
        if (task.revision.kind === "final") this.active = false;
        this.state(); this.drain();
      }
    }
    pause(message) {
      this.paused = true; this.discardPending("translation-paused");
      this.options.onClear(); this.options.onStatus(message); this.state();
    }
    finishPreviews() {
      this.previewsEnded = true; this.latest = null; this.discardPending("recording-ended");
      if (this.active && !this.paused) {
        this.options.onClear(); this.options.onStatus("等待完整录音的英文转录…");
      }
    }
    cancel(reason = "cancelled", message = "已停止自动翻译，英文字幕和录音不受影响。") {
      if (!this.active) return;
      this.active = false; this.history.cancelled = true; this.history.stop_reason = reason; this.latest = null;
      this.discardPending(reason, "cancelled");
      if (this.current) {
        this.current.entry.status = "cancelled"; this.current.entry.reason = reason;
        this.current.controller.abort();
      }
      this.options.onClear(); this.options.onStatus(message);
      this.state();
    }
  }
  window.LectureLiveTranslation = LiveTranslation;
})();

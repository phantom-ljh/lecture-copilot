"use strict";
(() => {
  const RATE = 16000, MAX_SAMPLES = RATE * 300, INTERVAL_MS = 4000, WINDOW_SECONDS = 12;
  function pcmWave(samples) {
    const count = samples.length;
    const buffer = new ArrayBuffer(44 + count * 2), view = new DataView(buffer);
    const ascii = (offset, value) => [...value].forEach((char, i) => view.setUint8(offset + i, char.charCodeAt(0)));
    ascii(0, "RIFF"); view.setUint32(4, 36 + count * 2, true); ascii(8, "WAVE"); ascii(12, "fmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); ascii(36, "data"); view.setUint32(40, count * 2, true);
    let offset = 44;
    for (const sample of samples) { view.setInt16(offset, sample, true); offset += 2; }
    return new Blob([buffer], {type: "audio/wav"});
  }
  class LiveCaptions {
    constructor(options) {
      this.options = options; this.active = true; this.capturing = true; this.busy = false;
      this.window = new window.LecturePCMWindow(RATE * WINDOW_SECONDS); this.lastPreviewEnd = 0; this.sequence = 0; this.finalTask = null;
      this.context = null; this.node = null; this.source = null; this.timer = null; this.controller = null;
      this.lastSubmittedEnd = 0; this.previewAttempts = 0; this.consecutiveFailures = 0; this.retryAfter = 0;
      this.history = {schema_version: "2", mode: "periodic-windowed", preview_window_seconds: WINDOW_SECONDS,
        preview_timebase: "captured-pcm", language: options.language,
        course: options.course, cancelled: false, failures: [], revisions: []};
    }
    async begin(stream) {
      let context;
      try {
        context = new AudioContext({sampleRate: RATE}); this.context = context;
        if (!context.audioWorklet || context.sampleRate !== RATE) throw new Error("worklet unavailable");
        // A stalled module load must not leave an open audio graph indefinitely.
        let timer;
        try {
          await Promise.race([context.audioWorklet.addModule("/assets/pcm-capture.js"),
            new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("worklet timeout")), 10000); })]);
        } finally { clearTimeout(timer); }
        if (!this.active || !this.capturing) { void context.close().catch(() => {}); return; }
        this.source = context.createMediaStreamSource(stream);
        this.node = new AudioWorkletNode(context, "lecture-pcm");
        this.node.port.onmessage = event => {
          if (!this.active || !this.capturing) return;
          const part = new Int16Array(event.data);
          if (this.window.total + part.length > MAX_SAMPLES) { this.previewFailed("字幕采集达到 5 分钟上限；停止后仍会转录完整录音。"); return; }
          this.window.append(part);
        };
        this.node.onprocessorerror = () => this.previewFailed("字幕音频处理失败；停止后仍会转录完整录音。");
        this.source.connect(this.node); this.node.connect(context.destination); // Processor outputs silence.
        let resumeTimer;
        try {
          await Promise.race([context.resume(), new Promise((_, reject) => {
            resumeTimer = setTimeout(() => reject(new Error("audio resume timeout")), 10000);
          })]);
        } finally { clearTimeout(resumeTimer); }
        if (!this.active || !this.capturing) return;
        if (context.state !== "running") throw new Error("audio interrupted");
        context.onstatechange = () => {
          if (this.active && this.capturing && context.state !== "running") {
            this.previewFailed("字幕音频采集已中断，预览暂停；停止后仍会转录完整录音。");
          }
        };
        this.timer = setInterval(() => this.preview(), INTERVAL_MS);
        this.options.onStatus("周期字幕已开启：约每 4 秒检查一次，文字暂定，可能被后续结果替换。");
      } catch {
        if (this.active && this.capturing) this.previewFailed("浏览器无法启动字幕采集；录音继续，停止后仍会转录完整录音。");
      }
    }
    closeCapture() {
      this.capturing = false; clearInterval(this.timer); this.timer = null;
      if (this.node) { this.node.port.onmessage = null; this.node.onprocessorerror = null; this.node.disconnect(); this.node.port.close(); }
      this.source?.disconnect();
      if (this.context) { this.context.onstatechange = null; if (this.context.state !== "closed") void this.context.close().catch(() => {}); }
      this.context = null; this.node = null; this.source = null; this.window = null;
    }
    previewFailed(message) {
      this.closeCapture(); if (this.active) this.options.onStatus(message);
    }
    preview() {
      // Skip busy intervals instead of queuing obsolete audio snapshots.
      if (!this.active || !this.capturing || this.busy || this.previewAttempts >= 79 || this.window.count < RATE
          || Date.now() < this.retryAfter || this.window.total / RATE - this.lastSubmittedEnd < 4) return;
      const snapshot = this.window.snapshot();
      const range = {start_seconds: snapshot.start_sample / RATE, end_seconds: snapshot.end_sample / RATE};
      const gap = range.start_seconds > this.lastPreviewEnd
        ? {start_seconds: this.lastPreviewEnd, end_seconds: range.start_seconds} : null;
      void this.request({blob: pcmWave(snapshot.samples), filename: "caption-preview.wav",
        kind: "preview", captured_seconds: range.end_seconds, window: range, gap_before: gap});
    }
    finish(blob, filename) {
      if (!this.active) return;
      this.closeCapture(); this.finalTask = {blob, filename, kind: "final"};
      this.options.onBusy(true);
      this.options.onStatus(this.busy ? "等待当前预览结束，再转录完整录音…" : "正在生成完整录音的最终转录…");
      this.drainFinal();
    }
    drainFinal() {
      if (!this.active || this.busy || !this.finalTask) return;
      const task = this.finalTask; this.finalTask = null;
      this.options.onStatus("正在生成完整录音的最终转录…"); void this.request(task);
    }
    async request(task) {
      this.busy = true; const started = Date.now(); let httpStatus = null;
      if (task.kind === "preview") {
        this.previewAttempts++; this.lastSubmittedEnd = task.window.end_seconds;
        this.options.onStatus("正在识别新音频；上一条字幕保留，完成后自动更新…");
      }
      const controller = new AbortController(); this.controller = controller;
      const timer = setTimeout(() => controller.abort(), (this.options.timeout + 60) * 1000);
      try {
        const data = new FormData(); data.append("file", task.blob, task.filename); data.append("language", this.options.language);
        if (this.options.course) {
          data.append("course_id", this.options.course.course_id); data.append("course_version", this.options.course.course_version);
        }
        if (this.options.useCourseHints) data.append("use_course_hints", "true");
        const response = await fetch(this.options.url, {method: "POST", body: data, signal: controller.signal});
        httpStatus = response.status ?? null;
        if (!response.ok) throw new Error({409: "课程版本已改变", 422: "音频或语言不符合要求",
          502: "转录失败或结果未通过校验（HTTP 502）",
          503: "本地转录组件不可用（HTTP 503）", 504: "转录超时"}[response.status] || "转录服务失败");
        const result = await response.json();
        if (!this.active) return;
        if (controller.signal.aborted) throw new DOMException("Aborted", "AbortError");
        const revision = {sequence: ++this.sequence, kind: task.kind,
          captured_seconds: task.captured_seconds ?? result.duration_seconds,
          window: task.window ?? null, gap_before: task.gap_before ?? null,
          received_at: new Date().toISOString(),
          service_wait_seconds: Math.max(0, Date.now() - started) / 1000, result};
        this.history.revisions.push(revision);
        if (task.kind === "preview") {
          this.lastPreviewEnd = task.window.end_seconds; this.consecutiveFailures = 0; this.retryAfter = 0;
        }
        if (task.kind === "final") {
          this.options.onFinal(result, revision); this.options.onStatus("完整录音转录完成。暂定字幕历史可单独下载，请对照录音核查。");
        } else if (!this.finalTask && this.capturing) {
          this.options.onPreview(result, revision); this.options.onStatus("暂定字幕已更新；仅显示最近最多 12 秒的文字，早期原始字幕保留在下载历史中。");
        }
      } catch (error) {
        if (!this.active) return;
        const reason = controller.signal.aborted ? "转录等待超时（服务器可能继续处理）" : error instanceof TypeError ? "无法连接转录服务" : error.message;
        // Retry only explicit worker failures/timeouts after a response. A network error or
        // aborted browser wait may leave server work running; do not submit more automatically.
        const recoverable = task.kind === "preview" && this.capturing && !this.finalTask
          && !controller.signal.aborted && (httpStatus === 502 || httpStatus === 504);
        if (task.kind === "preview") this.consecutiveFailures++;
        const retry = recoverable && this.consecutiveFailures <= 2 && this.previewAttempts < 79;
        const retrySeconds = retry ? this.consecutiveFailures * 4 : null;
        if (this.history.failures.length < 80) this.history.failures.push({kind: task.kind,
          window: task.window ?? null, http_status: httpStatus, reason,
          recovery: retry ? "next-fresh-window" : this.finalTask ? "final-pending" : "paused",
          retry_after_seconds: retrySeconds,
          service_wait_seconds: Math.max(0, Date.now() - started) / 1000, received_at: new Date().toISOString()});
        if (retry) {
          this.retryAfter = Date.now() + retrySeconds * 1000;
          this.options.onStatus(`${reason}；${retrySeconds} 秒后尝试新音频窗口（连续恢复 ${this.consecutiveFailures}/2），原录音继续保存。`);
        } else if (task.kind === "preview") {
          this.previewFailed(`${reason}；预览已暂停，停止后仍会尝试完整转录。`);
        } else { this.options.onFinalFailed?.(); this.options.onStatus(`${reason}。最终转录未完成，请用「生成原始文字」重试；录音仍可下载。`); }
      } finally {
        clearTimeout(timer); this.busy = false; this.controller = null;
        if (this.active) {
          if (task.kind === "final") { this.active = false; this.options.onBusy(false); }
          else {
            this.drainFinal();
            // Catch up immediately with fresh audio instead of waiting for another timer tick.
            if (!this.finalTask) this.preview();
          }
        }
      }
    }
    cancel() {
      this.active = false; this.history.cancelled = true; this.finalTask = null;
      this.controller?.abort(); this.closeCapture(); this.options.onBusy(false);
    }
  }
  window.LectureLiveCaptions = LiveCaptions;
})();

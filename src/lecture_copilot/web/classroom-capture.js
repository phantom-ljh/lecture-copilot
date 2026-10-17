"use strict";
(() => {
  const RATE = 16000;
  function wav(samples) {
    const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
    const text = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
    text(0, "RIFF"); view.setUint32(4, buffer.byteLength - 8, true); text(8, "WAVE");
    text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
    view.setUint16(22, 1, true); view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) view.setInt16(44 + i * 2, samples[i], true);
    return new Blob([buffer], {type: "audio/wav"});
  }
  class Capture {
    constructor(url, title, change, setup = null, segmentSeconds = 30) {
      if (![10, 15, 30].includes(segmentSeconds)) throw new Error("录制分段设置无效。");
      this.segmentSeconds = segmentSeconds;
      this.url = url; this.title = title; this.change = change; this.id = crypto.randomUUID();
      this.queue = []; this.next = 0; this.saved = null; this.phase = "starting";
      this.audioQuality = null;
      this.error = ""; this.failed = false; this.pumping = false; this.flushed = false;
      this.finishState = "completed"; this.generation = 0; this.cancelled = false;
      this.stream = null; this.context = null; this.node = null; this.source = null;
      this.closing = false; this.flushResolve = null;
      this.setup = setup;
    }
    notify() { if (!this.abandoned) this.change(this); }
    async request(path, options = {}, milliseconds = 15000) {
      let response, value;
      try {
        response = await fetch(this.url + path, {...options, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(milliseconds)});
      } catch (error) { throw this.transportFailure(error); }
      if (!response.ok) throw new Error(`保存失败（${response.status}）。`);
      try { value = await response.json(); }
      catch (error) { throw this.transportFailure(error); }
      if (value.capture_id !== this.id || value.title !== this.title
        || !["open", "completed", "interrupted"].includes(value.state)
        || !Array.isArray(value.chunks) || value.chunks.length !== value.chunk_count
        || value.chunk_count > 720 || value.sample_rate !== RATE) throw new Error("保存回执无效。");
      let total = 0;
      for (let i = 0; i < value.chunks.length; i++) {
        const chunk = value.chunks[i];
        if (chunk.sequence !== i || chunk.start_sample !== total
          || !Number.isInteger(chunk.sample_count) || chunk.sample_count <= 0 || chunk.sample_count > RATE * 30
          || chunk.size_bytes !== 44 + chunk.sample_count * 2 || !/^[0-9a-f]{64}$/.test(chunk.sha256)) throw new Error("片段回执无效。");
        total += chunk.sample_count;
      }
      if (total !== value.total_samples || total > RATE * 7200) throw new Error("采样时长回执无效。");
      return value;
    }
    transportFailure(error) {
      if (["TypeError", "TimeoutError"].includes(error?.name)) {
        const failure = new Error("音频上传连接中断或等待超时。");
        failure.captureNetworkFailure = true; return failure;
      }
      return error;
    }
    checkSavedPrefix(receipt) {
      if (receipt.chunk_count < this.saved.chunk_count || this.saved.chunks.some((old, i) =>
        ["sequence", "start_sample", "sample_count", "size_bytes", "sha256"].some(key => old[key] !== receipt.chunks[i]?.[key])))
        throw new Error("已保存音频来源发生变化。");
    }
    async uploadChunk(item) {
      const options = {method: "PUT", headers: {"Content-Type": "audio/wav"}, body: item.blob};
      try { return await this.request(`/${this.id}/chunks/${item.sequence}`, options); }
      catch (error) {
        if (!error.captureNetworkFailure || this.abandoned) throw error;
        // One bounded reconciliation; an already committed chunk needs no second PUT.
        const receipt = await this.request(`/${this.id}`, {}, 5000);
        if (this.abandoned) return null;
        this.checkSavedPrefix(receipt);
        if (receipt.state !== "open" || ![item.sequence, item.sequence + 1].includes(receipt.chunk_count))
          throw new Error("上传恢复进度不一致。");
        if (receipt.chunk_count === item.sequence + 1) return receipt;
        return this.request(`/${this.id}/chunks/${item.sequence}`, options);
      }
    }
    json(path, body) { return this.request(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}); }
    async start() {
      const generation = this.generation;
      this.notify();
      try {
        this.saved = await this.json("", {capture_id: this.id, title: this.title});
        if (this.cancelled) { this.finishState = "interrupted"; this.flushed = true; await this.pump(); return; }
        if (this.setup) {
          const prepared = await this.setup(this);
          if (generation !== this.generation || this.cancelled) return;
          this.saved = prepared;
        }
        const stream = await navigator.mediaDevices.getUserMedia({audio: true, video: false});
        if (generation !== this.generation || this.cancelled) { stream.getTracks().forEach(track => track.stop()); return; }
        this.stream = stream;
        if (!stream.getAudioTracks().some(track => track.readyState === "live")) throw new Error("没有可用的麦克风。");
        const Audio = window.AudioContext || window.webkitAudioContext;
        this.context = new Audio({sampleRate: RATE});
        if (this.context.sampleRate !== RATE || !this.context.audioWorklet) throw new Error("浏览器不支持所需音频采集格式。");
        await Promise.race([this.context.audioWorklet.addModule("/assets/classroom-worklet.js"),
          new Promise((_, reject) => { this.moduleTimer = setTimeout(() => reject(new Error("音频采集启动超时。")), 10000); })]);
        clearTimeout(this.moduleTimer);
        if (generation !== this.generation || this.cancelled) return;
        this.node = new AudioWorkletNode(this.context, "classroom-pcm", {processorOptions: {segmentSeconds: this.segmentSeconds, preview: !!this.preview}});
        this.node.port.onmessage = event => {
          if (event.data.type === "samples") {
            const samples = new Int16Array(event.data.buffer);
            const quality = event.data.quality;
            if (quality?.sample_count === samples.length && Number.isFinite(quality.rms)
              && quality.rms >= 0 && quality.rms <= 1 && Number.isInteger(quality.clipped_samples)
              && quality.clipped_samples >= 0 && quality.clipped_samples <= samples.length
              && Number.isInteger(quality.invalid_samples) && quality.invalid_samples >= 0
              && quality.invalid_samples <= samples.length) this.audioQuality = {...quality};
            this.queue.push({sequence: this.next++, blob: wav(samples), samples: samples.length});
            this.notify(); void this.pump();
            if (this.queue.length >= 3 && this.phase === "recording") void this.stop("interrupted", "上传积压，已停止采集。请保持页面打开并重试保存。");
          } else if (event.data.type === "preview") {
            if (this.preview && this.phase === "recording") {
              const samples = new Int16Array(event.data.buffer);
              void this.preview.submit({start_sample: event.data.start_sample,
                sample_count: samples.length, blob: wav(samples)})
                .catch(() => {}); // Preview failure must not interrupt durable audio capture.
              // The client has bounded admission (one active, one newest pending).
              // Return the worklet credit after handing off PCM, not after network inference.
              this.node?.port.postMessage("preview-done");
            } else this.node?.port.postMessage("preview-done");
          } else if (event.data.type === "stopped") this.flushResolve?.();
          else if (event.data.type === "backpressure") void this.stop("interrupted", "上传未及时确认，已停止采集。请保持页面打开并重试保存。");
          else if (event.data.type === "limit") void this.stop("completed", "已达到两小时采样上限。");
        };
        this.processorFailure = () => void this.stop("interrupted", "音频采集器失败，未确认缓冲可能丢失。", false);
        this.node.addEventListener("processorerror", this.processorFailure);
        this.source = this.context.createMediaStreamSource(stream);
        this.source.connect(this.node); this.node.connect(this.context.destination);
        await Promise.race([this.context.resume(), new Promise((_, reject) => {
          this.resumeTimer = setTimeout(() => reject(new Error("无法启动音频采集。")), 10000);
        })]);
        clearTimeout(this.resumeTimer);
        if (generation !== this.generation || this.cancelled) return;
        if (this.context.state !== "running") throw new Error("音频采集未运行。");
        this.phase = "recording";
        this.context.onstatechange = () => {
          if (this.phase === "recording" && this.context?.state !== "running") void this.stop("interrupted", "音频采集被系统中断；未采集期间的声音无法恢复。");
        };
        stream.getAudioTracks().forEach(track => { track.onended = () => void this.stop("interrupted", "麦克风已断开。"); });
        this.notify();
      } catch (error) {
        if (!this.cancelled) {
          if (!this.saved) this.failed = true;
          await this.stop("interrupted", error.message || "无法启动录制。");
        }
      }
    }
    release() {
      this.preview?.cancel();
      clearTimeout(this.moduleTimer); clearTimeout(this.resumeTimer);
      this.stream?.getTracks().forEach(track => { track.onended = null; track.stop(); }); this.stream = null;
      if (this.context) this.context.onstatechange = null;
      if (this.node) { this.node.port.onmessage = null; this.node.removeEventListener("processorerror", this.processorFailure); }
      this.source?.disconnect(); this.node?.disconnect(); this.source = null; this.node = null;
      const context = this.context; this.context = null;
      if (context) void context.close().catch(() => {});
    }
    async stop(state = "completed", message = "", flush = true) {
      if (["stopping", "pending", "done"].includes(this.phase)) return;
      this.cancelled = true; this.generation++; this.phase = "stopping";
      this.finishState = state; this.error = message; this.notify();
      if (this.node && flush) {
        let timer;
        try {
          await new Promise((resolve, reject) => {
            this.flushResolve = resolve;
            timer = setTimeout(() => reject(new Error("最后的音频缓冲无法确认，可能有未保存声音。")), 3000);
            this.node.port.postMessage("stop");
          });
        } catch (error) { this.finishState = "interrupted"; this.error = error.message; }
        finally { clearTimeout(timer); this.flushResolve = null; }
      }
      this.release(); this.flushed = true; this.phase = "pending"; this.notify();
      if (!this.failed) await this.pump();
    }
    async pump() {
      if (this.abandoned || this.pumping || this.failed || !this.saved || this.phase === "done") return;
      this.pumping = true;
      try {
        while (this.queue.length) {
          const item = this.queue[0];
          if (!item.sha) {
            const hash = await crypto.subtle.digest("SHA-256", await item.blob.arrayBuffer());
            item.sha = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
          }
          const receipt = await this.uploadChunk(item);
          if (this.abandoned) return;
          this.checkSavedPrefix(receipt);
          const chunk = receipt.chunks[item.sequence];
          if (receipt.state !== "open" || receipt.chunk_count !== item.sequence + 1 || chunk?.sha256 !== item.sha
            || chunk.sample_count !== item.samples) throw new Error("保存回执与上传音频不一致。");
          this.saved = receipt;
          this.queue.shift(); this.node?.port.postMessage("saved"); this.notify();
          if (this.abandoned) return;
        }
        if (this.flushed && !this.closing && !this.abandoned) {
          this.closing = true;
          this.saved = await this.json(`/${this.id}/close`, {expected_chunks: this.next, state: this.finishState});
          if (this.saved.state !== this.finishState || this.saved.chunk_count !== this.next) throw new Error("结束回执不一致。");
          this.phase = "done"; this.notify();
        }
      } catch (error) {
        this.failed = true; this.closing = false; this.error = `${error.message} 未确认片段仍在本页，刷新可能丢失。`;
        if (this.phase === "recording" || this.phase === "starting") await this.stop("interrupted", this.error);
        else this.notify();
      } finally { this.pumping = false; if (this.failed) this.notify(); }
    }
    async retry() {
      if (this.abandoned || this.pumping || this.retrying) return;
      this.retrying = true; this.failed = false; this.error = ""; this.notify();
      try {
        if (!this.saved) this.saved = await this.json("", {capture_id: this.id, title: this.title});
        await this.pump();
      } catch (error) { this.failed = true; this.error = error.message; this.notify(); }
      finally { this.retrying = false; if (this.phase !== "done") this.notify(); }
    }
    abandon() {
      this.abandoned = true; this.cancelled = true; this.generation++; this.release();
      // Never claim a confirmed close during navigation. Server retains an open prefix.
    }
  }
  window.LectureClassroomCapture = Capture;
})();

"use strict";
(() => {
  const MAX_BYTES = 3 * 1024 * 1024;
  async function sha(data) {
    return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), x => x.toString(16).padStart(2, "0")).join("");
  }
  async function read(response) {
    const reader = response.body.getReader(), parts = []; let size = 0;
    try {
      while (true) {
        const {done, value} = await reader.read(); if (done) break;
        size += value.length; if (size > MAX_BYTES) throw new Error("preview budget");
        parts.push(value);
      }
    } finally { await reader.cancel(); }
    const bytes = new Uint8Array(size); let at = 0;
    for (const part of parts) { bytes.set(part, at); at += part.length; }
    return JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes));
  }
  async function* lines(response) {
    const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", {fatal:true});
    let size = 0, pending = "";
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) { pending += decoder.decode(); break; }
        size += value.length; if (size > MAX_BYTES) throw new Error("preview budget");
        pending += decoder.decode(value, {stream:true});
        let at;
        while ((at = pending.indexOf("\n")) >= 0) {
          const line = pending.slice(0, at); pending = pending.slice(at + 1);
          if (!line) throw new Error("empty preview frame");
          yield JSON.parse(line);
        }
      }
      if (pending) throw new Error("incomplete preview frame");
    } finally { await reader.cancel(); }
  }
  function deltaBody(item, bytes, base) {
    const end = item.start_sample + item.sample_count;
    if (!base || item.start_sample < base.start || item.start_sample >= base.end
      || end <= base.end || ![48000,96000,144000].includes(end - base.end)) return null;
    const overlap = base.end - item.start_sample, previousOffset = item.start_sample - base.start;
    for (let at = 0; at < overlap * 2; at++)
      if (bytes[44 + at] !== base.bytes[44 + previousOffset * 2 + at]) return null;
    const pcm = bytes.subarray(44 + overlap * 2), header = bytes.slice(0, 44);
    const view = new DataView(header.buffer); view.setUint32(4, 36 + pcm.length, true); view.setUint32(40, pcm.length, true);
    return new Blob([header, pcm], {type:"audio/wav"});
  }
  class Preview {
    constructor(url, translate, change, incremental = false, latestOnly = false, busyRecovery = false) {
      this.url = new URL(url, location.href);
      if (this.url.origin !== location.origin || this.url.username || this.url.password || this.url.search || this.url.hash)
        throw new Error("临时字幕地址无效。");
      this.incremental = incremental === true && typeof crypto.randomUUID === "function"; this.session = this.incremental ? crypto.randomUUID() : null; this.uploadBaseline = null; this.hypothesis = null;
      this.translate = translate === true; this.change = change; this.closed = false;
      this.latestOnly = latestOnly === true; this.pendingWindow = null;
      this.busyRecovery = busyRecovery === true;
      this.inFlight = false; this.generation = 0; this.lastEnd = -1; this.committedEnd = 0; this.latestEnd = 0;
    }
    async submit(item) {
      if (this.closed) return;
      if (!Number.isInteger(item.start_sample) || item.start_sample < 0
        || ![48000,96000,144000].includes(item.sample_count) || item.start_sample + item.sample_count > 115200000
        || item.start_sample + item.sample_count <= Math.max(this.lastEnd, this.committedEnd)
        || !(item.blob instanceof Blob) || item.blob.size !== 44 + item.sample_count * 2) return;
      if (this.inFlight) {
        if (this.latestOnly && item.start_sample + item.sample_count > (this.pendingWindow?.end ?? -1)) {
          this.pendingWindow = {item:{start_sample:item.start_sample, sample_count:item.sample_count, blob:item.blob},
            end:item.start_sample + item.sample_count, received:performance.now()};
          this.busyWake?.();
        }
        return;
      }
      const prior = this.hypothesis;
      this.inFlight = true; this.lastEnd = item.start_sample + item.sample_count; const generation = this.generation;
      const controller = new AbortController(); this.controller = controller;
      const receivedAt = performance.now();
      const timer = setTimeout(() => controller.abort(new DOMException("Preview timed out", "TimeoutError")), 30000);
      let completionTimer = null, validatedInitial = null;
      this.change({status:"pending", value:null});
      try {
        const bytes = new Uint8Array(await item.blob.arrayBuffer()), hash = await sha(bytes);
        if (this.closed || generation !== this.generation || controller.signal.aborted
          || this.lastEnd <= this.committedEnd) return;
        const url = new URL(this.url); url.searchParams.set("start_sample", item.start_sample); url.searchParams.set("translate", this.translate); url.searchParams.set("stream", "true");
        let body = item.blob, delta = null;
        if (this.incremental) {
          url.searchParams.set("preview_session", this.session); url.searchParams.set("window_sha256", hash);
          if (prior) {
            url.searchParams.set("previous_source_sha256", prior.raw.source.sha256);
            url.searchParams.set("previous_text_sha256", prior.textHash);
          }
          delta = deltaBody(item, bytes, this.uploadBaseline);
          if (delta) {
            body = delta; url.searchParams.set("base_sha256", this.uploadBaseline.hash);
            url.searchParams.set("delta_start_sample", this.uploadBaseline.end);
          }
        }
        const send = payload => fetch(url, {method:"POST", body:payload, headers:{"Content-Type":"audio/wav"},
          credentials:"same-origin", cache:"no-store", redirect:"error", signal:controller.signal});
        let busyRetries = 0;
        const fresh = () => !this.closed && generation === this.generation && !controller.signal.aborted
          && this.lastEnd > this.committedEnd && !this.pendingWindow;
        const recover = async payload => {
          let response = await send(payload);
          // Only an explicit server busy hint permits retry. Never retry transport,
          // model or validation failures, and never queue native work server-side.
          while (response.status === 429 && this.latestOnly && this.busyRecovery && response.headers.get("Retry-After") === "1"
            && busyRetries < 1 && fresh() && performance.now() - receivedAt + 1000 < 2500) {
            await response.body?.cancel();
            if (!fresh()) throw new Error("preview superseded");
            await new Promise((resolve, reject) => {
              let timer;
              const finish = callback => {
                clearTimeout(timer); controller.signal.removeEventListener("abort", abort);
                if (this.busyWake === wake) this.busyWake = null;
                callback();
              };
              const wake = () => finish(resolve);
              const abort = () => finish(() => reject(controller.signal.reason));
              this.busyWake = wake; timer = setTimeout(wake, 1000);
              controller.signal.addEventListener("abort", abort, {once:true});
              if (controller.signal.aborted) abort();
            });
            if (!fresh() || performance.now() - receivedAt >= 2500) throw new Error("preview superseded");
            busyRetries++;
            response = await send(payload);
          }
          return response;
        };
        let response = await recover(body);
        if (delta && response.status === 409) {
          await response.body?.cancel(); this.uploadBaseline = null;
          if (this.closed || generation !== this.generation || controller.signal.aborted
            || this.lastEnd <= this.committedEnd) return;
          url.searchParams.delete("base_sha256"); url.searchParams.delete("delta_start_sample");
          response = await recover(item.blob);
        }
        if (!response.ok) { await response.body?.cancel(); throw new Error("preview unavailable"); }
        const validate = async (value, requested) => {
        const raw = value.transcription;
        if (value.scope !== "provisional-caption-v1" || value.stable !== false || value.start_sample !== item.start_sample
          || value.sample_count !== item.sample_count || raw?.source?.sha256 !== hash || raw.source.filename !== "preview.wav"
          || raw.source.size_bytes !== item.blob.size || raw.duration_seconds !== item.sample_count/16000 || raw.language !== "en"
          || raw.course != null || raw.decoding_hints != null || raw.corrected_text != null || typeof raw.raw_text !== "string"
          || raw.raw_text.length > 200000 || !Array.isArray(raw.segments) || raw.segments.length > 5000
          || raw.segments.map(s => s.text).join("") !== raw.raw_text
          || (Object.hasOwn(value, "cpu_threads") && ![2, 4].includes(value.cpu_threads))
          || (Object.hasOwn(value, "beam_size") && ![3, 5].includes(value.beam_size))
          || (Object.hasOwn(value, "decoding_policy") && !["native_fallback", "temperature_zero"].includes(value.decoding_policy))
          || (Object.hasOwn(value, "transcription_reused") && typeof value.transcription_reused !== "boolean")
          || !["not_requested","empty","completed","failed"].includes(value.translation_status)
          || (value.translation_status === "completed") !== (value.translation != null)
          || (!requested && value.translation_status !== "not_requested")
          || (requested && value.translation_status === "not_requested")) throw new Error("preview source mismatch");
        if (raw.words != null) {
          if (!Array.isArray(raw.words) || raw.words.length > 10000
            || raw.words.map(w => w.text).join("") !== raw.raw_text) throw new Error("word source mismatch");
          let previousStart = 0;
          for (const w of raw.words) {
            if (typeof w.text !== "string" || !w.text.trim() || w.text.length > 512
              || !Number.isFinite(w.start_seconds) || !Number.isFinite(w.end_seconds)
              || w.start_seconds < previousStart || w.end_seconds < w.start_seconds || w.end_seconds > raw.duration_seconds
              || !Number.isFinite(w.probability) || w.probability < 0 || w.probability > 1) throw new Error("word range mismatch");
            previousStart = w.start_seconds;
          }
        }
        if (value.agreement != null) {
          const a = value.agreement; let count = 0;
          if (a.policy !== "two-window-prefix-v1" || !raw.words || !Number.isInteger(a.matched_word_count)
            || a.matched_word_count < 0 || a.matched_word_count > 256
            || (a.previous_source_sha256 == null) !== (a.previous_text_sha256 == null)) throw new Error("agreement evidence mismatch");
          if (a.previous_source_sha256 != null) {
            if (!prior || prior.raw.source.sha256 !== a.previous_source_sha256 || prior.textHash !== a.previous_text_sha256
              || !(prior.start <= item.start_sample && item.start_sample < prior.end && prior.end < this.lastEnd))
              throw new Error("agreement prior mismatch");
            const old = prior.raw.words.filter(w => prior.start/16000 + w.start_seconds >= item.start_sample/16000);
            for (let i = 0; i < Math.min(raw.words.length, old.length); i++) {
              const w = raw.words[i], p = old[i], start = item.start_sample/16000 + w.start_seconds, end = item.start_sample/16000 + w.end_seconds;
              if (w.text !== p.text || Math.min(w.probability,p.probability) < 0.5
                || Math.abs(start - (prior.start/16000 + p.start_seconds)) > 0.5
                || Math.abs(end - (prior.start/16000 + p.end_seconds)) > 0.5
                || end > prior.end/16000 || w.end_seconds > raw.duration_seconds - 0.4) break;
              count++;
            }
          }
          if (count !== a.matched_word_count || a.consistent_prefix !== raw.words.slice(0,count).map(w=>w.text).join("")
            || typeof a.pending_text !== "string" || a.consistent_prefix + a.pending_text !== raw.raw_text)
            throw new Error("agreement prefix mismatch");
        }
        if (value.translation) {
          const tr = value.translation;
          if (tr.source_text !== raw.raw_text || tr.source_sha256 !== await sha(new TextEncoder().encode(raw.raw_text))
            || !Array.isArray(tr.chunks) || tr.chunks.length > 64 || tr.chunks.map(c => c.source_text).join("") !== raw.raw_text
            || tr.chunks.filter(c => c.translated_text).map(c => c.translated_text).join("\n") !== tr.translated_text
            || typeof tr.translated_text !== "string") throw new Error("preview translation mismatch");
        }
        };
        let value;
        if (response.headers.get("content-type")?.split(";")[0] === "application/x-ndjson") {
          let count = 0, initial;
          for await (const part of lines(response)) {
            count++;
            if (count > 2 || part.event !== (count === 1 ? "transcript" : "completed")
              || !part.value || Object.keys(part).length !== 2) throw new Error("preview frame sequence");
            await validate(part.value, count === 1 ? false : this.translate);
            if (count === 1) {
              initial = part.value;
              validatedInitial = initial;
              // A stalled Chinese/completion stream must not occupy the fresh-window
              // slot for the entire request budget. Bytes alone do not renew this lease.
              completionTimer = setTimeout(() => controller.abort(new DOMException("Preview completion timed out", "TimeoutError")), 5000);
              const textHash = initial.transcription.words != null ? await sha(new TextEncoder().encode(initial.transcription.raw_text)) : null;
              if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd) {
                if (textHash != null) this.hypothesis = {raw:initial.transcription, textHash, start:item.start_sample, end:this.lastEnd};
                this.latestEnd = this.lastEnd;
                this.change({status:this.translate ? "translating" : "recognized", value:initial});
              }
            } else {
              if ((initial.cpu_threads ?? 2) !== (part.value.cpu_threads ?? 2)
                  || (initial.beam_size ?? 5) !== (part.value.beam_size ?? 5)
                  || (initial.decoding_policy || "native_fallback") !== (part.value.decoding_policy || "native_fallback")
                  || initial.transcription_reused !== part.value.transcription_reused
                || JSON.stringify(initial.transcription) !== JSON.stringify(part.value.transcription)
                || JSON.stringify(initial.agreement) !== JSON.stringify(part.value.agreement))
                throw new Error("preview transcript changed during translation");
              value = part.value;
            }
          }
          if (count !== 2) throw new Error("preview completion missing");
        } else {
          value = await read(response); await validate(value, this.translate);
        }
        const textHash = value.transcription.words != null ? await sha(new TextEncoder().encode(value.transcription.raw_text)) : null;
        if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd) {
          if (textHash != null)
            this.hypothesis = {raw:value.transcription, textHash, start:item.start_sample, end:this.lastEnd};
          if (this.incremental) this.uploadBaseline = {bytes, hash, start:item.start_sample, end:this.lastEnd};
          this.latestEnd = this.lastEnd; this.change({status:"completed", value});
        }
      } catch (error) {
        this.uploadBaseline = null;
        if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd) {
          const interrupted = validatedInitial && (error?.name === "TypeError"
            || controller.signal.reason?.name === "TimeoutError");
          this.change(interrupted ? {status:"partial", value:validatedInitial} : {status:"unavailable", value:null});
        }
      } finally {
        clearTimeout(timer); clearTimeout(completionTimer); this.inFlight = false; if (this.controller === controller) this.controller = null;
        const next = this.pendingWindow; this.pendingWindow = null;
        if (next && !this.closed && generation === this.generation
          && next.end > Math.max(this.lastEnd, this.committedEnd) && performance.now() - next.received < 3000)
          void this.submit(next.item);
      }
    }
    confirm(end) {
      if (!Number.isInteger(end) || end < this.committedEnd || end > 115200000 || this.closed) return;
      this.committedEnd = end;
      if (this.pendingWindow?.end <= end) this.pendingWindow = null;
      if (this.uploadBaseline?.end <= end) this.uploadBaseline = null;
      if (this.hypothesis?.end <= end) this.hypothesis = null;
      if (this.inFlight && this.lastEnd <= end) this.controller?.abort();
      if (this.latestEnd <= end) this.change({status:"confirmed", value:null});
    }
    cancel() {
      this.closed = true; this.pendingWindow = null; this.uploadBaseline = null; this.hypothesis = null; this.generation++; this.controller?.abort(); this.change({status:"stopped", value:null});
    }
  }
  window.LectureClassroomPreviewClient = Preview;
})();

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
  class Preview {
    constructor(url, translate, change) {
      this.url = new URL(url, location.href);
      if (this.url.origin !== location.origin || this.url.username || this.url.password || this.url.search || this.url.hash)
        throw new Error("临时字幕地址无效。");
      this.translate = translate === true; this.change = change; this.closed = false;
      this.inFlight = false; this.generation = 0; this.lastEnd = -1; this.committedEnd = 0; this.latestEnd = 0;
    }
    async submit(item) {
      if (this.closed || this.inFlight) return;
      if (!Number.isInteger(item.start_sample) || item.start_sample < 0
        || ![48000,96000,144000].includes(item.sample_count) || item.start_sample + item.sample_count > 115200000
        || item.start_sample + item.sample_count <= Math.max(this.lastEnd, this.committedEnd)
        || !(item.blob instanceof Blob) || item.blob.size !== 44 + item.sample_count * 2) return;
      this.inFlight = true; this.lastEnd = item.start_sample + item.sample_count; const generation = this.generation;
      const controller = new AbortController(); this.controller = controller;
      const timer = setTimeout(() => controller.abort(), 30000);
      this.change({status:"pending", value:null});
      try {
        const hash = await sha(await item.blob.arrayBuffer());
        if (this.closed || generation !== this.generation) return;
        const url = new URL(this.url); url.searchParams.set("start_sample", item.start_sample); url.searchParams.set("translate", this.translate); url.searchParams.set("stream", "true");
        const response = await fetch(url, {method:"POST", body:item.blob, headers:{"Content-Type":"audio/wav"},
          credentials:"same-origin", cache:"no-store", redirect:"error", signal:controller.signal});
        if (!response.ok) throw new Error("preview unavailable");
        const validate = async (value, requested) => {
        const raw = value.transcription;
        if (value.scope !== "provisional-caption-v1" || value.stable !== false || value.start_sample !== item.start_sample
          || value.sample_count !== item.sample_count || raw?.source?.sha256 !== hash || raw.source.filename !== "preview.wav"
          || raw.source.size_bytes !== item.blob.size || raw.duration_seconds !== item.sample_count/16000 || raw.language !== "en"
          || raw.course != null || raw.decoding_hints != null || raw.corrected_text != null || typeof raw.raw_text !== "string"
          || raw.raw_text.length > 200000 || !Array.isArray(raw.segments) || raw.segments.length > 5000
          || raw.segments.map(s => s.text).join("") !== raw.raw_text
          || !["not_requested","empty","completed","failed"].includes(value.translation_status)
          || (value.translation_status === "completed") !== (value.translation != null)
          || (!requested && value.translation_status !== "not_requested")
          || (requested && value.translation_status === "not_requested")) throw new Error("preview source mismatch");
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
              if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd) {
                this.latestEnd = this.lastEnd;
                this.change({status:this.translate ? "translating" : "recognized", value:initial});
              }
            } else {
              if (JSON.stringify(initial.transcription) !== JSON.stringify(part.value.transcription))
                throw new Error("preview transcript changed during translation");
              value = part.value;
            }
          }
          if (count !== 2) throw new Error("preview completion missing");
        } else {
          value = await read(response); await validate(value, this.translate);
        }
        if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd) {
          this.latestEnd = this.lastEnd; this.change({status:"completed", value});
        }
      } catch {
        if (!this.closed && generation === this.generation && this.lastEnd > this.committedEnd)
          this.change({status:"unavailable", value:null});
      } finally {
        clearTimeout(timer); this.inFlight = false; if (this.controller === controller) this.controller = null;
      }
    }
    confirm(end) {
      if (!Number.isInteger(end) || end < this.committedEnd || end > 115200000 || this.closed) return;
      this.committedEnd = end;
      if (this.latestEnd <= end) this.change({status:"confirmed", value:null});
    }
    cancel() {
      this.closed = true; this.generation++; this.controller?.abort(); this.change({status:"stopped", value:null});
    }
  }
  window.LectureClassroomPreviewClient = Preview;
})();

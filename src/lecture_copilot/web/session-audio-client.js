"use strict";
((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureSessionAudioClient = api;
})(globalThis, () => {
  function validate(info, record) {
    const source = record.bundle.source_transcript.source;
    if (info?.session_id !== record.session_id || typeof info.stored !== "boolean"
      || info.source?.sha256 !== source.sha256 || info.source?.size_bytes !== source.size_bytes
      || info.source?.filename !== source.filename || (info.stored
        ? !["audio/wav", "audio/webm", "audio/ogg", "audio/mp4"].includes(info.media_type)
        : info.media_type !== null)) throw new Error("音频附件来源校验失败。");
    return info;
  }
  async function download(config, record, info, signal) {
    validate(info, record);
    if (!info.stored) throw new Error("此存档尚未保存原音频。");
    return downloadSource(`${config.sessions_url}/${record.session_id}/audio`,
      record.bundle.source_transcript.source, info.media_type, signal);
  }
  async function downloadSource(url, source, mediaType, signal) {
    const response = await fetch(url, {
      signal, cache: "no-store", redirect: "error"
    });
    if (signal.aborted) {
      await response.body?.cancel().catch(() => {});
      throw new DOMException("Aborted", "AbortError");
    }
    if (!response.ok) {
      await response.body?.cancel().catch(() => {});
      throw new Error(response.status === 404 ? "存档音频已不存在，请刷新状态。"
        : "存档音频读取失败，请检查本地存储后重试。");
    }
    const expected = source.size_bytes;
    const length = response.headers.get("Content-Length");
    if (expected <= 0 || expected > 16 * 1024 * 1024
      || response.headers.get("Content-Type")?.split(";")[0] !== mediaType
      || (length !== null && (!/^\d+$/.test(length) || Number(length) !== expected)) || !response.body) {
      await response.body?.cancel();
      throw new Error("音频附件大小或格式校验失败。");
    }
    const reader = response.body.getReader(), chunks = [];
    let bytes = 0, complete = false;
    try {
      while (true) {
        const {value, done} = await reader.read();
        if (signal.aborted) throw new DOMException("Aborted", "AbortError");
        if (done) { complete = true; break; }
        bytes += value.byteLength;
        if (bytes > expected) throw new Error("音频附件超过原始文件大小，已停止读取。");
        chunks.push(value);
      }
    } finally {
      if (!complete) await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
    if (bytes !== expected) throw new Error("音频附件不完整，请重新读取。");
    return new Blob(chunks, {type: mediaType});
  }
  return {validate, download, downloadSource};
});

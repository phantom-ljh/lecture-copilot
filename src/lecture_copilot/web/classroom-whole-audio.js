"use strict";
((root, factory) => {
  const api = factory(typeof module === "object" && module.exports
    ? require("./session-audio-client.js") : root.LectureSessionAudioClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomWholeAudio = api;
})(globalThis, audio => {
  const RATE = 16000, MAX_SAMPLES = RATE * 7200;
  function header(samples) {
    if (!Number.isInteger(samples) || samples < 0 || samples > MAX_SAMPLES) throw new Error("音频采样数超出范围。");
    const buffer = new ArrayBuffer(44), view = new DataView(buffer);
    const text = (offset, value) => [...value].forEach((char, i) => view.setUint8(offset + i, char.charCodeAt(0)));
    text(0, "RIFF"); view.setUint32(4, 36 + samples * 2, true); text(8, "WAVE"); text(12, "fmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, samples * 2, true);
    return buffer;
  }
  function validate(record) {
    if (!record || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(record.capture_id)
      || !["completed", "interrupted"].includes(record.state) || record.sample_rate !== RATE
      || !Number.isInteger(record.chunk_count) || record.chunk_count < 1 || record.chunk_count > 360
      || !Array.isArray(record.chunks) || record.chunks.length !== record.chunk_count
      || !Number.isInteger(record.total_samples) || record.total_samples < 1 || record.total_samples > MAX_SAMPLES) throw new Error("请先结束录制，确认已保存的音频段。");
    let samples = 0;
    record.chunks.forEach((chunk, sequence) => {
      if (chunk.sequence !== sequence || chunk.start_sample !== samples || !Number.isInteger(chunk.sample_count)
        || chunk.sample_count < 1 || chunk.sample_count > RATE * 30 || chunk.size_bytes !== 44 + chunk.sample_count * 2
        || typeof chunk.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(chunk.sha256)) throw new Error("整堂音频采样顺序或来源无效。");
      samples += chunk.sample_count;
    });
    if (samples !== record.total_samples) throw new Error("整堂音频总采样数不一致。");
    return record;
  }
  const aborted = signal => {if (signal.aborted) throw new DOMException("Aborted", "AbortError");};
  async function assemble(base, record, signal, progress = () => {}) {
    const snapshot = structuredClone(validate(record));
    const parts = [header(snapshot.total_samples)], mappings = [];
    for (const chunk of snapshot.chunks) {
      aborted(signal);
      const source = {size_bytes: chunk.size_bytes, sha256: chunk.sha256};
      const blob = await audio.downloadSource(`${base}/${snapshot.capture_id}/chunks/${chunk.sequence}/audio`, source, "audio/wav", signal);
      aborted(signal);
      // Hash only a bounded 30-second source, never materialize the entire class as an ArrayBuffer.
      const data = await blob.arrayBuffer(), digest = await crypto.subtle.digest("SHA-256", data);
      aborted(signal);
      const sha = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
      const expected = new Uint8Array(header(chunk.sample_count)), actual = new Uint8Array(data, 0, 44);
      if (sha !== chunk.sha256 || expected.some((byte, i) => byte !== actual[i])) throw new Error(`第 ${chunk.sequence + 1} 段音频校验失败，未生成整堂文件。`);
      parts.push(blob.slice(44));
      mappings.push({sequence: chunk.sequence, original_wav_sha256: sha, original_wav_size_bytes: blob.size,
        output_pcm_byte_offset: 44 + chunk.start_sample * 2, output_pcm_size_bytes: chunk.sample_count * 2});
      progress(chunk.sequence + 1, snapshot.chunk_count);
    }
    aborted(signal);
    const blob = new Blob(parts, {type: "audio/wav"});
    if (blob.size !== 44 + snapshot.total_samples * 2) throw new Error("整堂音频文件大小不一致。");
    const manifest = {schema_version: "1", kind: "classroom_concatenated_pcm", capture: snapshot,
      time_basis: "sample_offset_seconds", policy: "canonical_pcm_concatenation_without_resampling_or_gap_filling",
      output: {filename: `classroom-${snapshot.capture_id}-whole.wav`, size_bytes: blob.size,
        sample_rate: RATE, channels: 1, bits_per_sample: 16, total_samples: snapshot.total_samples}, chunks: mappings};
    return {blob, manifest};
  }
  return {header, validate, assemble};
});

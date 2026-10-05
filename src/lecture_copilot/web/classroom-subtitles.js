"use strict";
((root, factory) => {
  const api = factory(typeof module === "object" && module.exports
    ? require("./classroom-transcript-client.js") : root.LectureClassroomTranscriptClient);
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureClassroomSubtitles = api;
})(globalThis, client => {
  const timestamp = (milliseconds, separator) => {
    const ms = milliseconds % 1000, seconds = Math.floor(milliseconds / 1000);
    return `${String(Math.floor(seconds / 3600)).padStart(2, "0")}:${String(Math.floor(seconds / 60) % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}${separator}${String(ms).padStart(3, "0")}`;
  };
  const display = text => text.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, " ").replace(/\s+/gu, " ").trim().replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  function build(record, language, source) {
    client.validateExport(record, language, source);
    if (!["completed", "interrupted"].includes(record.state)) throw new Error("请先结束录制。");
    const cues = [], audit = [], empty = [], srt = [], vtt = ["WEBVTT\n\n"];
    const encoder = new TextEncoder();
    let segments = 0, captionBytes = 0;
    for (const transcript of source.transcripts) {
      if (transcript === null) continue;
      const chunk = record.chunks[transcript.sequence];
      const lower = Math.ceil(chunk.start_sample / 16), upper = Math.floor((chunk.start_sample + chunk.sample_count) / 16);
      if (!transcript.result.segments.length) empty.push(transcript.sequence);
      for (const [segment_index, segment] of transcript.result.segments.entries()) {
        if (++segments > 20000) throw new Error("字幕超过 20000 个原始片段，请分别下载各段原始 JSON。");
        const entry = {sequence: transcript.sequence, segment_index, cue: null, reason: null};
        const text = display(segment.text);
        const originalStart = chunk.start_sample / 16 + segment.start_seconds * 1000;
        const originalEnd = chunk.start_sample / 16 + segment.end_seconds * 1000;
        let start = Math.max(lower, Math.floor(originalStart)), end = Math.min(upper, Math.ceil(originalEnd));
        if (!text) entry.reason = "blank_text";
        else if (originalStart >= upper || end < start || start >= upper) entry.reason = "outside_representable_audio";
        else {
          if (end === start) end = start + 1;
          const number = cues.length + 1;
          entry.cue = number; entry.start_ms = start; entry.end_ms = end;
          entry.timing_adjusted = start !== originalStart || end !== originalEnd;
          const cue = {number, sequence: transcript.sequence, segment_index, start_ms: start, end_ms: end, text};
          cues.push(cue);
          const srtBlock = `${number}\n${timestamp(start, ",")} --> ${timestamp(end, ",")}\n${text}\n\n`;
          const vttBlock = `${number}\n${timestamp(start, ".")} --> ${timestamp(end, ".")}\n${text}\n\n`;
          captionBytes += encoder.encode(srtBlock).length + encoder.encode(vttBlock).length;
          if (captionBytes > 8 * 1024 * 1024) throw new Error("字幕文件超过 8 MiB，请分别下载原始 JSON。");
          srt.push(srtBlock); vtt.push(vttBlock);
        }
        audit.push(entry);
      }
    }
    const bundle = {schema_version: "1", kind: "classroom_original_subtitles", source,
      policy: "sample_offset_ms; floor_start_ceil_end; clamp_inside_chunk; minimum_1ms; controls_replaced_whitespace_collapsed_markup_escaped; preserve_overlaps",
      empty_sequences: empty, cues, audit, srt: srt.join(""), vtt: vtt.join("")};
    const json = JSON.stringify(bundle);
    if (new Blob([json]).size > 64 * 1024 * 1024) throw new Error("字幕来源清单超过 64 MiB，请分别下载原始 JSON。");
    return {srt: bundle.srt, vtt: bundle.vtt, json, cue_count: cues.length,
      omitted_count: audit.filter(item => item.reason).length, missing_count: source.missing_sequences.length};
  }
  return {build};
});

"use strict";
(() => {
  const $ = id => document.getElementById(id);
  let config = null, source = null, result = null, generation = 0, controller = null, busy = false;
  const warnings = {
    asr_unverified: "摘录来自 ASR 原始输出，可能包含误识别；请对照录音核查。",
    extractive_selection: "按时段和词频选择原始片段，未生成新结论；摘录不保证覆盖所有重点。",
    range_boundary_segments: "部分片段跨出所选时段，原始文字和时间戳完整保留。",
    timestamp_recovery: "来源转录曾因时间戳越界重解码，首次原始结果保留在导出中。",
    no_speech: "完整转录未检测到语音。",
    no_segments_in_range: "所选时段没有可摘录的转录片段；不代表录音中没有声音。"
  };
  function render(data, current = generation) {
    result = data;
    const start = data.time_range.start_seconds, end = data.time_range.end_seconds;
    $("notes-list").replaceChildren(); $("notes-warnings").replaceChildren();
    window.dispatchEvent(new CustomEvent("notes-snapshot", {detail: data}));
    $("notes-info").textContent = `${start.toFixed(1)}–${end.toFixed(1)} 秒 · ${data.eligible_segment_count} 个可选片段 · 已摘录 ${data.highlights.length} 个 · 未摘录 ${data.omitted_segment_count} 个`;
    for (const code of data.warnings) { const p = document.createElement("p"); p.textContent = warnings[code]; $("notes-warnings").append(p); }
    for (const h of data.highlights) {
      const card = document.createElement("article"); card.className = "note-card";
      const time = document.createElement("p"); time.className = "note-time";
      time.textContent = `${h.start_seconds.toFixed(1)}–${h.end_seconds.toFixed(1)} 秒 · 原始片段 ${h.segment_index + 1}${h.crosses_requested_boundary ? " · 跨出所选时段" : ""}`;
      const quote = document.createElement("blockquote"); quote.textContent = h.text;
      const seek = document.createElement("button"); seek.type = "button"; seek.className = "secondary"; seek.textContent = "定位回放";
      seek.addEventListener("click", () => {
        const player = $("audio-player");
        if (current !== generation || !player.getAttribute("src") || player.readyState < 1 || Number.isNaN(player.duration)) {
          $("notes-status").textContent = "当前录音尚未就绪，无法定位回放。"; return;
        }
        player.currentTime = Math.min(h.start_seconds, player.duration);
        player.play().catch(() => { if (current === generation) $("notes-status").textContent = "已定位，请使用播放器开始回放。"; });
      });
      card.append(time, quote, seek);
      if (data.course_links) {
        const group = data.course_links.segments.find(g => g.segment_index === h.segment_index);
        const title = document.createElement("p"); title.textContent = "课件词面匹配 · 不代表原文正确或含义一致"; card.append(title);
        if (!group.matches.length) { const p = document.createElement("p"); p.textContent = "未发现已确认术语或明确章节/公式的完整标签匹配。"; card.append(p); }
        for (const entry of group.matches) {
          const detail = document.createElement("details"), summary = document.createElement("summary");
          summary.textContent = `${entry.label} · ${entry.status === "confirmed" ? "人工确认条目" : "明确提取条目"}`;
          detail.append(summary);
          const value = document.createElement("p"); value.textContent = `当前条目：${entry.value}`; detail.append(value);
          const original = document.createElement("p"); original.textContent = `原始提取：${entry.original_label} · ${entry.original_value}`; detail.append(original);
          for (const evidence of entry.evidence) {
            const documentSource = data.course_links.sources.find(s => s.source.id === evidence.source_document_id);
            for (const locator of [evidence.locator, ...evidence.additional_locators]) {
              const p = document.createElement("p");
              p.textContent = `${documentSource.source.filename} · ${locator.page_number ? `页 ${locator.page_number}` : ""}${locator.slide_number ? ` 幻灯片 ${locator.slide_number}` : ""}${locator.sheet_name ? ` 工作表 ${locator.sheet_name} ${locator.cell_range || ""}` : ""} · ${(locator.section_path || []).join(" / ") || "章节未提供"}`; detail.append(p);
            }
            const q = document.createElement("blockquote"); q.textContent = evidence.quote; detail.append(q);
          }
          card.append(detail);
        }
        if (group.omitted_matches) { const p = document.createElement("p"); p.textContent = `另有 ${group.omitted_matches} 个匹配未展示。`; card.append(p); }
      }
      $("notes-list").append(card);
    }
    $("notes-output").hidden = false; $("notes-status").textContent = "原文摘录完成，请结合完整转录与录音核查。";
  }
  window.LectureNotes = {restore(data) {
    if (!data) return;
    invalidate("正在恢复摘录…");
    $("notes-mode").value = "range";
    $("notes-start").value = String(data.time_range.start_seconds);
    $("notes-end").value = String(data.time_range.end_seconds);
    $("notes-course").checked = !!data.course_links;
    controls(); render(data);
    $("notes-status").textContent = "已恢复存档摘录；课件依据为保存时的版本快照，请结合原文核查。";
  }};
  function controls() {
    $("notes-button").disabled = busy || !config || !source;
    $("notes-cancel").hidden = !busy;
    $("notes-course").disabled = !source?.course;
    const ranged = $("notes-mode").value === "range";
    $("notes-range").hidden = !ranged;
    $("notes-start").disabled = !ranged;
    $("notes-end").disabled = !ranged;
  }
  function invalidate(message) {
    generation++; controller?.abort(); controller = null; busy = false; result = null;
    window.dispatchEvent(new CustomEvent("notes-snapshot", {detail: null}));
    $("notes-output").hidden = true; $("notes-list").replaceChildren();
    $("notes-warnings").replaceChildren(); $("notes-status").textContent = message; controls();
  }
  window.addEventListener("transcript-snapshot", event => {
    source = event.detail ? structuredClone(event.detail) : null;
    $("notes-course").checked = false;
    $("notes-start").value = "0";
    $("notes-end").value = source ? String(source.duration_seconds) : "";
    $("notes-start").max = $("notes-end").max = source ? String(source.duration_seconds) : "300";
    invalidate(source ? "可生成完整录音摘录，或选择时间段补听。" : "等待完整录音转录。摘录不会拼接暂定字幕。");
  });
  ["notes-mode", "notes-start", "notes-end", "notes-count", "notes-course"].forEach(id => {
    $(id).addEventListener("input", () => invalidate("选择已改变，请重新生成摘录。"));
  });
  $("notes-form").addEventListener("submit", async event => {
    event.preventDefault();
    if ($("notes-button").disabled) return;
    const snapshot = structuredClone(source), ranged = $("notes-mode").value === "range";
    const start = ranged ? Number($("notes-start").value) : 0;
    const end = ranged ? Number($("notes-end").value) : snapshot.duration_seconds;
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || start >= end || end > snapshot.duration_seconds) {
      invalidate("时间范围无效：起点须早于终点，且不能超过完整录音时长。"); return;
    }
    invalidate("正在选择可核查的原始片段…");
    const current = generation, owner = new AbortController(); controller = owner; busy = true; controls();
    const payload = {request_id: crypto.randomUUID(), transcript: snapshot,
      time_range: {start_seconds: start, end_seconds: end}, max_highlights: Number($("notes-count").value), link_course: $("notes-course").checked};
    const timer = setTimeout(() => {
      if (current === generation) invalidate("摘录等待超时，可重试；原文保留。");
    }, 10000);
    try {
      const data = await window.LectureNotesClient.request(config, payload, owner.signal);
      if (current !== generation) return;
      render(data, current);
    } catch (error) {
      if (current === generation) $("notes-status").textContent = owner.signal.aborted ? "摘录等待超时，可重试；原文保留。" : error.message || "摘录失败，请重试。";
    } finally {
      clearTimeout(timer);
      if (current === generation) { busy = false; controller = null; controls(); }
    }
  });
  $("notes-cancel").addEventListener("click", () => invalidate("已取消摘录等待，原始转录保留。"));
  $("notes-download").addEventListener("click", () => {
    if (!source || !result) return;
    const bundle = {schema_version: "1", source_transcript: source, notes: result};
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "lecture-excerpts.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  window.addEventListener("pagehide", () => { source = null; invalidate("等待完整录音转录。"); });
  fetch("/ui/config", {cache: "no-store"}).then(r => { if (!r.ok) throw new Error(); return r.json(); })
    .then(value => {
      if (typeof value.notes_url !== "string" || new URL(value.notes_url, location.href).origin !== location.origin) throw new Error();
      config = value; controls();
    }).catch(() => { $("notes-status").textContent = "摘录服务配置不可用，请刷新重试。"; controls(); });
  controls();
})();

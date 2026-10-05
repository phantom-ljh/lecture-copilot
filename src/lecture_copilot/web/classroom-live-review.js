"use strict";
(() => {
  const $ = id => document.getElementById(id);
  let config = null, reader = null, latest = null;
  let selectedKeys = {text: null, summary: null};
  const blockers = new Map();
  const seconds = samples => (samples / 16000).toFixed(2);
  function clearOutput() {
    $("classroom-review-output").hidden = true;
    $("classroom-review-content").replaceChildren(); $("classroom-review-info").textContent = "";
  }
  function controls() {
    $("classroom-review").hidden = !reader;
    $("classroom-review-refresh").disabled = !reader;
    $("classroom-review-open").disabled = !reader || reader.active || !reader.entries.length;
    $("classroom-review-cancel").hidden = !reader?.active;
    $("classroom-review-entry").disabled = !reader || reader.active || !reader.entries.length;
    const i = reader?.entries.findIndex(e => e.key === $("classroom-review-entry").value) ?? -1;
    $("classroom-review-prev").disabled = !reader || reader.active || i <= 0;
    $("classroom-review-next").disabled = !reader || reader.active || i < 0 || i >= reader.entries.length - 1;
    for (const button of $("classroom-review-content").querySelectorAll("button[data-review-play]")) {
      button.disabled = button.dataset.reviewPlay === "unavailable" || !canPlay();
    }
  }
  function canPlay() {
    return !!reader?.value && !reader.active && latest?.capture_id === reader.value.record.capture_id
      && latest.state !== "open" && ![...blockers.values()].some(Boolean)
      && !window.LectureRecorder?.microphoneBusy();
  }
  function changed(value) {
    if (reader !== value) return;
    const select = $("classroom-review-entry"), chosen = selectedKeys[value.mode] ?? select.value;
    select.replaceChildren();
    for (const entry of value.entries) {
      const sequence = value.mode === "summary" ? Math.floor(entry.end_sequence / 4) * 4 : entry.sequence;
      const last = value.indexRecord.chunks[value.mode === "summary" ? entry.end_sequence : sequence];
      const first = value.indexRecord.chunks[sequence], option = document.createElement("option");
      option.value = entry.key;
      option.textContent = `${value.mode === "summary" ? "摘要窗" : "音频段"} ${value.mode === "summary" ? Math.floor(entry.end_sequence / 4) + 1 : entry.sequence + 1} · ${seconds(first.start_sample)}–${seconds(last.start_sample + last.sample_count)} 秒`
        + (entry.translation?.state === "completed" ? " · 已有译文" : "");
      select.append(option);
    }
    if (value.entries.some(e => e.key === chosen)) select.value = chosen;
    if (value.entries.length) selectedKeys[value.mode] = select.value;
    $("classroom-review-status").textContent = value.error ? `回看失败：${value.error}` : value.active ? "正在读取并核对已保存来源…"
      : value.indexRecord ? `${value.record.title} · ${value.entries.length} 项已保存内容。新结果需刷新列表；当前查看内容保持不变。`
      : "点击刷新读取已保存历史，无需停止录音。";
    clearOutput();
    if (value.value) render(value.value);
    controls();
  }
  function text(tag, content) { const node = document.createElement(tag); node.textContent = content; return node; }
  function playButton(value, sequence, segmentIndex = null) {
    const target = window.LectureClassroomLiveReviewClient.playback(value, sequence, segmentIndex);
    const button = text("button", target ? (segmentIndex === null ? "回听本段原音频" : "回听此原句") : "起点超过已保存音频，无法定位");
    button.type = "button"; button.className = "secondary";
    button.dataset.reviewPlay = target ? "available" : "unavailable";
    button.addEventListener("click", () => {
      if (!target || reader?.value !== value || !canPlay()) return;
      window.dispatchEvent(new CustomEvent("classroom-play-request", {detail: target}));
    });
    return button;
  }
  function segments(value, list) {
    const r = value.original, all = r.result.segments;
    const detail = document.createElement("details"); detail.append(text("summary", `原文分句与课堂时间 · ${all.length} 条`));
    const info = text("p", ""), rows = document.createElement("div"), previous = text("button", "上一页原句"), next = text("button", "下一页原句");
    previous.type = next.type = "button"; previous.className = next.className = "secondary";
    let offset = 0;
    function page() {
      rows.replaceChildren(); info.textContent = all.length ? `第 ${offset + 1}–${Math.min(offset + 50, all.length)} 条，共 ${all.length} 条。` : "没有分句时间；仍可回听整段音频。";
      for (let i = offset; i < Math.min(offset + 50, all.length); i++) {
        const s = all[i], row = document.createElement("article");
        row.append(text("p", `原句 ${r.sequence}:${i} · 课堂 ${seconds(r.start_sample + s.start_seconds * 16000)}–${seconds(r.start_sample + s.end_seconds * 16000)} 秒`),
          text("blockquote", s.text), playButton(value, r.sequence, i)); rows.append(row);
      }
      previous.disabled = offset === 0; next.disabled = offset + 50 >= all.length; controls();
    }
    previous.addEventListener("click", () => { offset = Math.max(0, offset - 50); page(); });
    next.addEventListener("click", () => { if (offset + 50 < all.length) { offset += 50; page(); } });
    detail.append(info, rows, previous, next); list.append(detail); page();
  }
  function render(value) {
    const list = $("classroom-review-content");
    if (value.mode === "text") {
      const r = value.original;
      $("classroom-review-info").textContent = `原文 · 第 ${r.sequence + 1} 段 · ${seconds(r.start_sample)}–${seconds(r.start_sample + r.sample_count)} 秒 · 检测语言 ${r.result.language}`;
      list.append(text("h4", "识别原文"), text("pre", r.result.raw_text));
      list.append(playButton(value, r.sequence), text("p", r.result.timestamp_recovery
        ? "原文时间戳经过恢复，请核对定位；译文仍按整段音频对齐。" : "分句时间来自原始识别，可能不准确；译文仍按整段音频对齐。"));
      segments(value, list);
      if (window.LectureClassroomTranslationClient.eligibility(r.result) === "empty") list.append(text("p", "识别未返回可读文字，请核对录音。"));
      if (value.translation) {
        list.append(text("h4", "已保存中文译文"), text("pre", value.translation.result.translated_text), text("p",
          value.translation.result.numeric_review.requires_review ? "原文与译文的数字存在差异，请核查。" : "数字表面核查未发现差异；不代表译文含义准确。"));
      } else list.append(text("p", value.translationState ? window.LectureClassroomTranslationClient.labels[value.translationState] : "本堂课未开启自动翻译。"));
    } else {
      const r = value.summary, first = r.source.sources[0], last = r.source.sources.at(-1);
      $("classroom-review-info").textContent = `摘要 · ${seconds(first.start_sample)}–${seconds(last.start_sample + last.sample_count)} 秒 · ${r.output.model_name}`;
      if (!r.output.draft.points.length) list.append(text("p", "此窗口无可总结的已保存识别文字，请核对录音。"));
      for (const point of r.output.draft.points) {
        const article = document.createElement("article"); article.append(text("p", point.text));
        for (const id of point.citations) {
          const source = r.source.segments.find(s => s.id === id);
          article.append(text("p", `原句 ${id} · 课堂 ${seconds(value.record.chunks[source.sequence].start_sample + source.start_seconds * 16000)} 秒`), text("blockquote", source.text),
            playButton(value, source.sequence, source.segment_index));
        }
        list.append(article);
      }
    }
    $("classroom-review-output").hidden = false;
  }
  function snapshot(record) {
    latest = record?.live_plan ? structuredClone(record) : null;
    if (!latest) { reader?.cancel(); reader = null; clearOutput(); controls(); return; }
    if (!config) return;
    if (!reader || reader.record.capture_id !== latest.capture_id) {
      reader?.cancel(); selectedKeys = {text: null, summary: null}; reader = new window.LectureClassroomLiveReviewClient.Reader(config, latest, changed);
      $("classroom-review-mode").value = "text"; changed(reader);
    } else {
      try { reader.update(latest); controls(); }
      catch (error) { reader.cancel(); reader.entries = []; reader.indexRecord = null; reader.value = null; reader.error = error.message; changed(reader); }
    }
  }
  window.addEventListener("classroom-snapshot", event => snapshot(event.detail));
  window.addEventListener("classroom-live-review-snapshot", event => snapshot(event.detail));
  $("classroom-review-refresh").addEventListener("click", () => void reader?.refresh($("classroom-review-mode").value));
  $("classroom-review-mode").addEventListener("change", () => void reader?.refresh($("classroom-review-mode").value));
  $("classroom-review-open").addEventListener("click", () => void reader?.open($("classroom-review-entry").value));
  $("classroom-review-entry").addEventListener("change", () => { if (reader) selectedKeys[reader.mode] = $("classroom-review-entry").value; reader?.cancel(); if (reader) { reader.value = null; clearOutput(); controls(); } });
  for (const [id, delta] of [["classroom-review-prev", -1], ["classroom-review-next", 1]]) {
    $(id).addEventListener("click", () => {
      const select = $("classroom-review-entry"), i = reader?.entries.findIndex(e => e.key === select.value) ?? -1;
      const entry = reader?.entries[i + delta]; if (entry && !reader.active) { select.value = entry.key; selectedKeys[reader.mode] = entry.key; void reader.open(entry.key); }
    });
  }
  $("classroom-review-cancel").addEventListener("click", () => reader?.cancel());
  for (const event of ["classroom-workspace-busy", "classroom-transcription-state", "classroom-translation-state", "classroom-notes-state", "classroom-summary-state", "classroom-search-state", "classroom-live-state"]) {
    window.addEventListener(event, value => { blockers.set(event, !!value.detail); controls(); });
  }
  window.addEventListener("recorder-state", controls);
  window.addEventListener("pagehide", () => snapshot(null));
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error();
      const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin
        || !Number.isFinite(value.summary_timeout_seconds) || value.summary_timeout_seconds < 10 || value.summary_timeout_seconds > 300) throw new Error();
      config = value; snapshot(latest);
    } catch { $("classroom-review-status").textContent = "无法读取回看配置，请刷新页面。"; }
  })();
})();

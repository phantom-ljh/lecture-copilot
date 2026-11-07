"use strict";
(() => {
  const $ = id => document.getElementById(id);
  let config = null, reader = null, latest = null;
  let selectedKeys = {text: null, summary: null};
  let range = null, visibleEntries = [], filterError = "";
  let exportOwner = null;
  const blockers = new Map();
  const seconds = samples => (samples / 16000).toFixed(2);
  function clearOutput() {
    cancelExport(); $("classroom-review-export-status").textContent = "";
    $("classroom-review-output").hidden = true;
    $("classroom-review-content").replaceChildren(); $("classroom-review-info").textContent = "";
  }
  function controls() {
    $("classroom-review").hidden = !reader;
    $("classroom-review-refresh").disabled = !reader;
    $("classroom-review-open").disabled = !reader || reader.active || !visibleEntries.length;
    $("classroom-review-cancel").hidden = !reader?.active;
    $("classroom-review-entry").disabled = !reader || reader.active || !visibleEntries.length;
    $("classroom-review-apply").disabled = !reader?.indexRecord || reader.active;
    for (const id of ["classroom-review-range", "classroom-review-start", "classroom-review-end"]) $(id).disabled = !reader || reader.active;
    const i = visibleEntries.findIndex(e => e.key === $("classroom-review-entry").value);
    $("classroom-review-prev").disabled = !reader || reader.active || i <= 0;
    $("classroom-review-next").disabled = !reader || reader.active || i < 0 || i >= visibleEntries.length - 1;
    for (const button of $("classroom-review-content").querySelectorAll("button[data-review-play]")) {
      button.disabled = button.dataset.reviewPlay === "unavailable" || !canPlay();
    }
    for (const id of ["classroom-review-json", "classroom-review-txt"]) $(id).disabled = !canExport();
    for (const button of $("classroom-review-content").querySelectorAll("button[data-review-export]")) button.disabled = button.dataset.reviewExport !== "available" || !canExport();
  }
  const canExport = () => !!reader?.value && !reader.active && !exportOwner && !filterError
    && latest?.capture_id === reader.value.record.capture_id;
  function cancelExport() {
    if (exportOwner) { exportOwner.abort(); exportOwner = null; $("classroom-review-export-status").textContent = "导出已取消，未生成文件。"; }
  }
  async function download(value, format, view, current = () => true) {
    if (reader?.value !== value || !canExport() || !current()) return;
    const owner = new AbortController(); exportOwner = owner; controls();
    const timer = setTimeout(() => owner.abort(), 10000);
    $("classroom-review-export-status").textContent = "正在核对已读取的来源并准备学习资料…";
    try {
      const file = await window.LectureClassroomReviewExportClient.file(value, format, view, owner.signal);
      if (exportOwner !== owner || owner.signal.aborted || reader?.value !== value || !current()) return;
      const url = URL.createObjectURL(new Blob([file.content], {type: file.mime})), link = document.createElement("a");
      link.href = url; link.download = file.filename; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      $("classroom-review-export-status").textContent = "已生成所选学习资料；仅含已保存来源，无新增模型推理。";
    } catch (error) {
      if (exportOwner === owner) $("classroom-review-export-status").textContent = owner.signal.aborted ? "导出已取消或超时，未生成文件。" : error.message;
    } finally {
      clearTimeout(timer); if (exportOwner === owner) { exportOwner = null; controls(); }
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
    visibleEntries = []; filterError = "";
    if (value.indexRecord) {
      try { visibleEntries = window.LectureClassroomLiveReviewClient.historyEntries(value.indexRecord, value.mode, value.entries, range); }
      catch (error) { filterError = error.message; }
    }
    select.replaceChildren();
    for (const entry of visibleEntries) {
      const sequence = value.mode === "summary" ? Math.floor(entry.end_sequence / 4) * 4 : entry.sequence;
      const last = value.indexRecord.chunks[value.mode === "summary" ? entry.end_sequence : sequence];
      const first = value.indexRecord.chunks[sequence], option = document.createElement("option");
      option.value = entry.key;
      option.textContent = `${value.mode === "summary" ? "摘要窗" : "音频段"} ${value.mode === "summary" ? Math.floor(entry.end_sequence / 4) + 1 : entry.sequence + 1} · ${seconds(first.start_sample)}–${seconds(last.start_sample + last.sample_count)} 秒`
        + (entry.translation?.state === "completed" ? " · 已有译文" : "");
      select.append(option);
    }
    if (visibleEntries.some(e => e.key === chosen)) select.value = chosen;
    if (visibleEntries.length) selectedKeys[value.mode] = select.value;
    if (value.value) {
      const key = String(value.value.mode === "text" ? value.value.original.sequence : value.value.summary.end_sequence);
      if (!visibleEntries.some(e => e.key === key)) value.value = null;
    }
    $("classroom-review-filter-status").textContent = filterError || (value.indexRecord
      ? `显示 ${visibleEntries.length} / ${value.entries.length} 项；已刷新保存范围 0–${seconds(value.indexRecord.total_samples)} 秒。${range ? `当前课堂范围 ${range.start_seconds}–${range.end_seconds} 秒；跨边界的音频段和摘要窗保留完整内容。` : "当前未限制时间。"}`
      : "先刷新历史，再按已保存的课堂时间筛选；跨边界的音频段和摘要窗保留完整内容。");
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
      if (!button.isConnected || !target || reader?.value !== value || !canPlay()) return;
      window.dispatchEvent(new CustomEvent("classroom-play-request", {detail: target}));
    });
    return button;
  }
  function segments(value, list) {
    const r = value.original, all = r.result.segments;
    const detail = document.createElement("details"); detail.append(text("summary", `原文分句与课堂时间 · ${all.length} 条`));
    const info = text("p", ""), rows = document.createElement("div"), previous = text("button", "上一页原句"), next = text("button", "下一页原句");
    info.setAttribute("role", "status"); info.setAttribute("aria-live", "polite");
    previous.type = next.type = "button"; previous.className = next.className = "secondary";
    const form = document.createElement("form"), label = text("label", "在本段原句中查找（英文字母忽略大小写）"), query = document.createElement("input"), submit = text("button", "查找本段原句"), reset = text("button", "清除关键词");
    query.type = "search"; query.placeholder = "例如 depreciation；仅查找本段原文"; query.setAttribute("aria-label", "本段原句关键词");
    submit.type = "submit"; reset.type = "button"; submit.className = reset.className = "secondary";
    label.append(query); form.append(label, submit, reset);
    const json = text("button", "下载全部匹配原句与来源 JSON"), txt = text("button", "下载全部匹配原句 TXT");
    for (const button of [json, txt]) { button.type = "button"; button.className = "secondary"; button.dataset.reviewExport = "unavailable"; form.append(button); }
    let offset = 0, term = "", result = null;
    function page() {
      cancelExport();
      rows.replaceChildren(); result = null;
      json.dataset.reviewExport = txt.dataset.reviewExport = "unavailable";
      try { result = window.LectureClassroomLiveReviewClient.segmentPage(value, term, range, offset); }
      catch (error) { info.textContent = error.message; previous.disabled = next.disabled = true; controls(); return; }
      info.textContent = term || range ? `匹配 ${result.total} / ${all.length} 条本段原句；${result.total ? `显示第 ${offset + 1}–${Math.min(offset + 50, result.total)} 条。` : "没有匹配原句。"}时间为课堂时间，跨边界原句保留完整文字。`
        : all.length ? `第 ${offset + 1}–${Math.min(offset + 50, all.length)} 条，共 ${all.length} 条。` : "没有分句时间；仍可回听整段音频。";
      for (const {segment: s, segment_index: i} of result.hits) {
        const row = document.createElement("article");
        row.append(text("p", `原句 ${r.sequence}:${i} · 课堂 ${seconds(r.start_sample + s.start_seconds * 16000)}–${seconds(r.start_sample + s.end_seconds * 16000)} 秒`),
          text("blockquote", s.text), playButton(value, r.sequence, i)); rows.append(row);
      }
      previous.disabled = offset === 0; next.disabled = offset + 50 >= result.total;
      json.dataset.reviewExport = txt.dataset.reviewExport = result.total ? "available" : "unavailable"; controls();
    }
    previous.addEventListener("click", () => { offset = Math.max(0, offset - 50); page(); });
    next.addEventListener("click", () => { if (result && offset + 50 < result.total) { offset += 50; page(); } });
    form.addEventListener("submit", event => { event.preventDefault(); term = query.value; offset = 0; page(); });
    query.addEventListener("input", () => { cancelExport(); rows.replaceChildren(); result = null; previous.disabled = next.disabled = true; json.dataset.reviewExport = txt.dataset.reviewExport = "unavailable"; info.textContent = "关键词已修改，请点击查找本段原句。"; controls(); });
    reset.addEventListener("click", () => { query.value = term = ""; offset = 0; page(); });
    for (const [button, format] of [[json, "json"], [txt, "txt"]]) button.addEventListener("click", () => {
      const expected = result; if (!expected?.total || !button.isConnected) return;
      void download(value, format, {matches: true, query: expected.query, time_range: range}, () => result === expected && button.isConnected);
    });
    detail.append(form, info, rows, previous, next); list.append(detail); page();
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
          window.LectureClassroomTranslationClient.recoveryWarning(value.translation.result)
          + (value.translation.result.numeric_review.requires_review ? "原文与译文的数字存在差异，请核查。" : "数字表面核查未发现差异；不代表译文含义准确。")));
      } else list.append(text("p", value.translationState ? window.LectureClassroomTranslationClient.labels[value.translationState] : "本堂课未开启自动翻译。"));
    } else {
      const r = value.summary, first = r.source.sources[0], last = r.source.sources.at(-1);
      $("classroom-review-info").textContent = `摘要 · ${seconds(first.start_sample)}–${seconds(last.start_sample + last.sample_count)} 秒 · ${r.output.model_name}`;
      if (!r.output.draft.points.length) list.append(text("p", "此窗口无可总结的已保存识别文字，请核对录音。"));
      window.LectureClassroomSummaryClient.appendEvidenceReview(list, r);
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
    if (!latest) { reader?.cancel(); reader = null; visibleEntries = []; clearOutput(); controls(); return; }
    if (!config) return;
    if (!reader || reader.record.capture_id !== latest.capture_id) {
      reader?.cancel(); selectedKeys = {text: null, summary: null}; range = null;
      $("classroom-review-range").checked = false; $("classroom-review-start").value = "0"; $("classroom-review-end").value = String(Math.max(0.01, latest.total_samples / 16000));
      reader = new window.LectureClassroomLiveReviewClient.Reader(config, latest, changed);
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
  $("classroom-review-filter").addEventListener("submit", event => {
    event.preventDefault(); if (!reader?.indexRecord || reader.active) return;
    const number = id => $(id).value.trim() ? Number($(id).value) : NaN;
    range = $("classroom-review-range").checked ? {start_seconds: number("classroom-review-start"), end_seconds: number("classroom-review-end")} : null;
    changed(reader);
  });
  for (const [id, delta] of [["classroom-review-prev", -1], ["classroom-review-next", 1]]) {
    $(id).addEventListener("click", () => {
      const select = $("classroom-review-entry"), i = visibleEntries.findIndex(e => e.key === select.value);
      const entry = visibleEntries[i + delta]; if (entry && !reader.active) { select.value = entry.key; selectedKeys[reader.mode] = entry.key; void reader.open(entry.key); }
    });
  }
  $("classroom-review-cancel").addEventListener("click", () => reader?.cancel());
  for (const [id, format] of [["classroom-review-json", "json"], ["classroom-review-txt", "txt"]]) $(id).addEventListener("click", () => { if (reader?.value) void download(reader.value, format, {time_range: range}); });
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

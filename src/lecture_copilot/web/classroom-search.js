"use strict";
(() => {
  const $ = id => document.getElementById(id), client = window.LectureClassroomSearchClient;
  let config = null, record = null, page = null, criteria = null, controller = null, generation = 0;
  const blockers = new Map();
  const busy = () => !!controller || [...blockers.values()].some(Boolean);
  function controls() {
    const blocked = busy() || !config || !record || record.state === "open";
    $("classroom-search-submit").disabled = blocked;
    for (const id of ["classroom-overview-count", "classroom-search-mode", "classroom-search-query", "classroom-search-range", "classroom-search-start", "classroom-search-end", "classroom-search-limit"]) $(id).disabled = blocked;
    const overview = $("classroom-search-mode").value === "overview";
    $("classroom-search-query").disabled = blocked || overview;
    $("classroom-search-submit").textContent = overview ? "生成原句概览" : "查找／按时间补听";
    $("classroom-search-limit-label").hidden = overview;
    $("classroom-overview-count-label").hidden = !overview;
    $("classroom-search-prev").disabled = blocked || !page || overview || page.request.offset === 0;
    $("classroom-search-next").disabled = blocked || !page || overview || page.request.offset + page.hits.length >= page.total_hits;
    $("classroom-search-download").disabled = blocked || !page;
    $("classroom-search-cancel").hidden = !controller;
    const translated = $("classroom-search-mode").value === "translation";
    $("classroom-search-query").placeholder = translated ? "例如 折旧" : "例如 depreciation";
    $("classroom-search-prev").textContent = translated ? "上一页匹配译文" : "上一页匹配原句";
    $("classroom-search-next").textContent = translated ? "下一页匹配译文" : "下一页匹配原句";
    $("classroom-search-download").textContent = overview ? "下载概览原句与来源 JSON" : translated ? "下载本页双语与来源 JSON" : "下载本页原句与来源 JSON";
  }
  function emit() { window.dispatchEvent(new CustomEvent("classroom-search-state", {detail: !!controller})); }
  function clear() {
    generation++; controller?.abort(); controller = null; page = null; criteria = null;
    $("classroom-search-results").replaceChildren(); $("classroom-search-status").textContent = ""; emit(); controls();
  }
  function render() {
    const list = $("classroom-search-results"); list.replaceChildren();
    const overview = page.kind === "classroom_extractive_overview";
    const translated = page.kind === "classroom_translation_search";
    const missing = page.coverage.filter(c => c.state === "missing_transcript").length;
    const empty = page.coverage.filter(c => c.state === "empty").length;
    const coverage = translated ? Object.entries(page.coverage.reduce((counts, entry) => {
      counts[entry.state] = (counts[entry.state] || 0) + 1; return counts;
    }, {})).map(([state, count]) => `${window.LectureClassroomTranslationClient.labels[state]} ${count} 段`).join("；")
      : `尚未转录 ${missing} 段；空识别 ${empty} 段`;
    $("classroom-search-status").textContent = overview ? `已选 ${page.hits.length} 条原句；可选 ${page.eligible_segment_count} 条；未入选 ${page.omitted_segment_count} 条。${coverage}。选句依据为时间分布、英语提示词、数字和词数；未入选不代表不重要。${record.state === "interrupted" ? "录制中断，可能缺少未保存声音。" : ""}` : `匹配 ${page.total_hits} ${translated ? "段译文" : "条原句"}；本页 ${page.hits.length} 条，第 ${Math.floor(page.request.offset / page.request.limit) + 1} 页。${coverage}。${record.state === "interrupted" ? "录制中断，可能缺少未保存声音。" : ""}`;
    for (const hit of page.hits) {
      const row = document.createElement("div"), button = document.createElement("button"), text = document.createElement("p"), info = document.createElement("p");
      row.className = "transcript-segment"; button.type = "button"; button.className = "secondary";
      button.textContent = `课堂 ${hit.start_seconds.toFixed(2)}–${hit.end_seconds.toFixed(2)} 秒 · ${translated ? "回听音频段" : "回听原句"}`;
      const local = hit.start_seconds - record.chunks[hit.sequence].start_sample / 16000;
      button.disabled = local > record.chunks[hit.sequence].sample_count / 16000;
      const captureId = record.capture_id;
      button.addEventListener("click", () => window.dispatchEvent(new CustomEvent("classroom-play-request", {
        detail: {capture_id: captureId, sequence: hit.sequence, seconds: local}
      })));
      text.textContent = hit.text;
      if (translated) {
        const source = document.createElement("p"); source.className = "bilingual-search-source";
        source.textContent = "原始转录：" + page.sources.find(s => s.sequence === hit.sequence).result.raw_text;
        row.append(source);
      }
      info.textContent = translated ? `音频段 ${hit.sequence + 1} · 中文为整段译文，尚无句级时间对齐。${hit.crosses_requested_boundary ? "音频段跨越选择范围，已保留完整双语内容。" : ""}${hit.requires_numeric_review ? "译文数字表面值不同，请核查数字。" : ""}${hit.timestamp_recovery ? "原文时间戳经过恢复，请复核。" : ""}`
        : `音频段 ${hit.sequence + 1} · 原句索引 ${hit.segment_index}。${hit.crosses_requested_boundary ? "原句跨越选择范围，已保留完整原句。" : ""}${hit.timestamp_recovery ? "时间戳经过恢复，请复核定位。" : ""}`;
      row.prepend(button, text); row.append(info); list.append(row);
    }
    controls();
  }
  async function run(offset = 0, fresh = false) {
    if (busy() || !config || !record || record.state === "open") return;
    let request;
    if (fresh) {
      criteria = {mode: $("classroom-search-mode").value, language: $("classroom-language").value, query: $("classroom-search-query").value,
        time_range: $("classroom-search-range").checked ? {start_seconds: Number($("classroom-search-start").value),
          end_seconds: Number($("classroom-search-end").value)} : null,
        limit: Number($("classroom-search-limit").value), max_highlights: Number($("classroom-overview-count").value)};
      if (criteria.time_range && (!Number.isFinite(criteria.time_range.start_seconds) || !Number.isFinite(criteria.time_range.end_seconds)
        || criteria.time_range.start_seconds < 0 || criteria.time_range.start_seconds >= criteria.time_range.end_seconds
        || criteria.time_range.end_seconds > record.total_samples / 16000)) {
        page = null; $("classroom-search-results").replaceChildren(); $("classroom-search-status").textContent = "请选择已保存音频内的有效时间范围。"; controls(); return;
      }
    }
    if (!criteria) return;
    const {mode, max_highlights, ...filters} = criteria;
    request = {...filters, offset, expected_snapshot_sha256: fresh ? null : page?.snapshot_sha256 ?? null};
    if (mode === "overview") request = {language: filters.language, time_range: filters.time_range, max_highlights, expected_snapshot_sha256: null};
    page = null; $("classroom-search-results").replaceChildren();
    const owner = new AbortController(), token = ++generation; controller = owner; controls(); emit();
    const snapshot = structuredClone(record), timer = setTimeout(() => owner.abort(), 60000);
    $("classroom-search-status").textContent = mode === "translation" ? "正在核查已保存双语来源…" : "正在核查已保存原文…";
    try {
      const selectedClient = mode === "translation" ? window.LectureClassroomBilingualSearchClient : client;
      const result = mode === "overview"
        ? await window.LectureClassroomOverviewClient.overview(config, snapshot, request, owner.signal)
        : await selectedClient.search(config, snapshot, request, owner.signal);
      if (controller !== owner || token !== generation || owner.signal.aborted) return;
      page = result; render();
    } catch (error) {
      if (controller === owner && token === generation) $("classroom-search-status").textContent = owner.signal.aborted
        ? "检索等待已取消或超时，请重新检索。" : error.message;
    } finally {
      clearTimeout(timer);
      if (controller === owner) { controller = null; controls(); emit(); }
    }
  }
  $("classroom-search-form").addEventListener("submit", event => { event.preventDefault(); void run(0, true); });
  $("classroom-search-prev").addEventListener("click", () => { if (page) void run(Math.max(0, page.request.offset - page.request.limit)); });
  $("classroom-search-next").addEventListener("click", () => { if (page) void run(page.request.offset + page.request.limit); });
  $("classroom-search-cancel").addEventListener("click", () => controller?.abort());
  $("classroom-search-download").addEventListener("click", () => {
    if (!page || busy()) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(page)], {type: "application/json"})), link = document.createElement("a");
    link.href = url; link.download = `classroom-search-${record.capture_id}-${page.kind}-${page.request.language}-${page.request.offset ?? "overview"}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  for (const id of ["classroom-overview-count", "classroom-search-mode", "classroom-search-query", "classroom-search-range", "classroom-search-start", "classroom-search-end", "classroom-search-limit"]) {
    $(id).addEventListener("change", clear);
  }
  $("classroom-search-query").addEventListener("input", clear);
  $("classroom-language").addEventListener("change", clear);
  window.addEventListener("classroom-snapshot", event => {
    clear(); record = event.detail ? structuredClone(event.detail) : null;
    $("classroom-search-panel").hidden = !record;
    $("classroom-search-start").value = "0"; $("classroom-search-end").value = record ? String(record.total_samples / 16000) : "0";
    controls();
  });
  for (const event of ["classroom-workspace-busy", "classroom-transcription-state", "classroom-translation-state", "classroom-notes-state", "classroom-summary-state", "classroom-live-state"]) {
    window.addEventListener(event, value => { blockers.set(event, !!value.detail); controls(); });
  }
  window.addEventListener("pagehide", () => { clear(); record = null; controls(); });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error();
      const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin) throw new Error();
      config = value;
    } catch { $("classroom-search-status").textContent = "无法读取课堂检索配置，请刷新页面。"; }
    controls();
  })();
})();

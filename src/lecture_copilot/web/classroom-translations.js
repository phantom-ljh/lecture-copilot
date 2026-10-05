"use strict";
(() => {
  let summaryBusy = false, liveBusy = false;
  const $ = id => document.getElementById(id), client = window.LectureClassroomTranslationClient, rawClient = window.LectureClassroomTranscriptClient;
  let config = null, record = null, index = null, queue = null, generation = 0, controller = null, current = null;
  let reading = false, searchBusy = false, notesBusy = false, asrBusy = false, workspaceBusy = false;
  const language = () => $("classroom-language").value;
  function emit() { window.dispatchEvent(new CustomEvent("classroom-translation-state", {detail: !!queue?.active || reading})); }
  function controls() {
    const busy = !!queue?.active || reading || asrBusy || searchBusy || notesBusy || liveBusy || summaryBusy || workspaceBusy;
    $("classroom-translate").disabled = busy || !record || record.state === "open" || !config?.translation_available || !index?.entries.some(e => e.state === "pending");
    for (const id of ["classroom-translation-refresh", "classroom-translation-open", "classroom-bilingual-json", "classroom-bilingual-txt"]) $(id).disabled = busy || !record || record.state === "open";
    $("classroom-translation-chunk").disabled = busy || !record?.chunk_count;
    $("classroom-translation-cancel").hidden = !queue?.active && !reading;
    $("classroom-bilingual-chunk-json").disabled = busy || !current;
  }
  function reset() {
    generation++; queue?.cancel(); queue = null; controller?.abort(); controller = null; reading = false; current = null;
    $("classroom-translation-output").hidden = true; emit();
  }
  function summary() {
    if (!index) return;
    const counts = {};
    for (const entry of index.entries) counts[entry.state] = (counts[entry.state] || 0) + 1;
    $("classroom-translation-status").textContent = Object.entries(counts).map(([s, n]) => `${client.labels[s]} ${n} 段`).join("；") || "此录制没有保存音频段。";
    if (!config.translation_available) $("classroom-translation-status").textContent += " 本地翻译模型未配置，已有结果仍可查看和导出。";
    const select = $("classroom-translation-chunk"), previous = select.value;
    select.replaceChildren();
    for (const entry of index.entries) {
      const option = document.createElement("option"); option.value = String(entry.sequence);
      option.textContent = `第 ${entry.sequence + 1} 段 · ${client.labels[entry.state]}`; select.append(option);
    }
    if (record.chunks[Number(previous)]) select.value = previous;
  }
  async function read(action, metadata = false) {
    if (!config || !record || queue?.active || reading || (!metadata && (asrBusy || searchBusy || notesBusy || liveBusy || summaryBusy || workspaceBusy))) return;
    const token = generation, owner = new AbortController(); controller = owner; reading = true; controls(); emit();
    const timer = setTimeout(() => owner.abort(), 60000);
    try { await action(owner, token); }
    catch (error) {
      if (generation === token && controller === owner) $("classroom-translation-status").textContent = owner.signal.aborted ? "等待已取消或超时，请刷新进度；已保存结果保留。" : error.message;
    } finally {
      clearTimeout(timer);
      if (controller === owner) { controller = null; reading = false; controls(); emit(); }
    }
  }
  function reader() { return new client.Queue(config, record, language(), () => {}); }
  async function refresh(message = "") {
    await read(async (owner, token) => {
      const value = client.index(record, language(), await reader().fetch(`/translations?language=${language()}`, {}, owner));
      if (generation !== token || owner.signal.aborted) return;
      index = value; summary(); $("classroom-translation-status").textContent += message;
    }, true);
  }
  async function open() {
    await read(async (owner, token) => {
      const sequence = Number($("classroom-translation-chunk").value), entry = index?.entries[sequence];
      current = null; $("classroom-translation-output").hidden = true;
      if (!entry || entry.state !== "completed") { $("classroom-translation-status").textContent = client.labels[entry?.state] || "请先刷新翻译进度。"; return; }
      const source = reader();
      const raw = await source.fetch(`/chunks/${sequence}/transcript?language=${language()}`, {}, owner);
      const value = await source.fetch(`/chunks/${sequence}/translation?language=${language()}`, {}, owner);
      await client.validate(record, language(), entry, value, raw, rawClient, owner.signal);
      if (generation !== token || owner.signal.aborted) return;
      current = {transcript: raw, translation: value, language: language()};
      $("classroom-bilingual-source").textContent = raw.result.raw_text;
      $("classroom-bilingual-target").textContent = value.result.translated_text;
      $("classroom-bilingual-info").textContent = `第 ${sequence + 1} 段 · ${(value.start_sample / 16000).toFixed(2)} 秒起 · ${value.result.engine} / ${value.result.model_name} · 独立机器译文，原始转录未修改。`;
      $("classroom-bilingual-review").textContent = window.LectureTranslationClient.numericWarning(value.result);
      $("classroom-translation-output").hidden = false;
    });
  }
  async function exportFile(format) {
    await read(async (owner, token) => {
      const snapshot = structuredClone(record), selectedLanguage = language();
      const blob = await rawClient.exportFile(config, snapshot, selectedLanguage, format, owner.signal, "translations");
      if (format === "json") await client.validateExport(snapshot, selectedLanguage, JSON.parse(await blob.text()), rawClient, owner.signal);
      if (generation !== token || owner.signal.aborted) return;
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = `classroom-bilingual-${snapshot.capture_id}-${selectedLanguage}.${format}`;
      document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      $("classroom-translation-status").textContent = "已下载原文与已保存译文；缺失、空结果和不支持翻译的状态保留在文件中。音频单独下载。";
    });
  }
  $("classroom-translate").addEventListener("click", () => {
    if (!record || !config?.translation_available || queue?.active || reading || asrBusy || searchBusy || notesBusy || liveBusy || summaryBusy || workspaceBusy || record.state === "open") return;
    $("classroom-translation-output").hidden = true; current = null;
    const owner = new client.Queue(config, record, language(), value => {
      if (queue !== value) return;
      emit(); controls();
      $("classroom-translation-status").textContent = `已保存 ${value.entries.filter(e => e.state === "completed").length} 段译文。${value.active ? "正在依序翻译，请保持页面打开。" : value.error || "处理结束。"}`;
      if (!value.active) { queue = null; void refresh(value.error ? ` 处理已停止：${value.error}` : ""); }
    });
    queue = owner; void owner.run(); controls();
  });
  $("classroom-translation-cancel").addEventListener("click", () => {
    if (queue?.active) {
      queue.cancel(); queue = null; emit(); controls();
      $("classroom-translation-status").textContent = "已停止等待及后续翻译；服务端当前结果可能继续保存，请刷新核查。";
    } else controller?.abort();
  });
  $("classroom-translation-refresh").addEventListener("click", () => void refresh());
  $("classroom-translation-open").addEventListener("click", () => void open());
  $("classroom-bilingual-chunk-json").addEventListener("click", () => {
    if (!current || reading || queue?.active) return;
    const payload = {schema_version: "1", kind: "classroom_bilingual_chunk", capture: record,
      requested_language: current.language, transcript: current.transcript, translation: current.translation};
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload)], {type: "application/json"})), link = document.createElement("a");
    link.href = url; link.download = `classroom-bilingual-${record.capture_id}-${current.translation.sequence}-${current.language}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("classroom-bilingual-json").addEventListener("click", () => void exportFile("json"));
  $("classroom-bilingual-txt").addEventListener("click", () => void exportFile("txt"));
  window.addEventListener("classroom-snapshot", event => {
    reset(); record = event.detail ? structuredClone(event.detail) : null; index = null;
    $("classroom-translation-panel").hidden = !record;
    if (record && config) void refresh(); controls();
  });
  $("classroom-language").addEventListener("change", () => { reset(); index = null; void refresh(); });
  window.addEventListener("classroom-transcription-state", event => {
    asrBusy = !!event.detail; controls(); if (!asrBusy && config && record && !reading && !queue?.active && !workspaceBusy) void refresh();
  });
  window.addEventListener("classroom-notes-state", event => { notesBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-search-state", event => { searchBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-workspace-busy", event => { workspaceBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-live-state", event => { liveBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-summary-state", event => { summaryBusy = !!event.detail; controls(); });
  window.addEventListener("pagehide", () => { reset(); record = null; index = null; });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error(); const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin
        || !Number.isFinite(value.translation_timeout_seconds) || value.translation_timeout_seconds < 10 || value.translation_timeout_seconds > 180) throw new Error();
      config = value; if (record) void refresh();
    } catch { $("classroom-translation-status").textContent = "无法读取翻译配置，请刷新页面。"; }
    controls();
  })();
})();


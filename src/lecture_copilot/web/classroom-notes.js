"use strict";
(() => {
  let summaryBusy = false, liveBusy = false;
  const $ = id => document.getElementById(id), client = window.LectureClassroomNotesClient, rawClient = window.LectureClassroomTranscriptClient;
  let config = null, record = null, index = null, queue = null, generation = 0, controller = null, current = null;
  let reading = false, asrBusy = false, searchBusy = false, translationBusy = false, workspaceBusy = false;
  const language = () => $("classroom-language").value;
  function emit() { window.dispatchEvent(new CustomEvent("classroom-notes-state", {detail: !!queue?.active || reading})); }
  function controls() {
    const busy = !!queue?.active || reading || asrBusy || searchBusy || translationBusy || liveBusy || summaryBusy || workspaceBusy;
    $("classroom-extract").disabled = busy || !record || record.state === "open" || !index?.entries.some(e => e.state === "pending");
    for (const id of ["classroom-notes-refresh", "classroom-notes-open", "classroom-excerpts-json", "classroom-excerpts-txt"]) $(id).disabled = busy || !record || record.state === "open";
    $("classroom-notes-chunk").disabled = busy || !record?.chunk_count;
    $("classroom-notes-cancel").hidden = !queue?.active && !reading;
    $("classroom-excerpts-chunk-json").disabled = busy || !current;
  }
  function reset() {
    generation++; queue?.cancel(); queue = null; controller?.abort(); controller = null; reading = false; current = null;
    $("classroom-notes-output").hidden = true; emit();
  }
  function summary() {
    if (!index) return;
    const counts = {};
    for (const entry of index.entries) counts[entry.state] = (counts[entry.state] || 0) + 1;
    $("classroom-notes-status").textContent = Object.entries(counts).map(([s, n]) => `${client.labels[s]} ${n} 段`).join("；") || "此录制没有保存音频段。";
    const select = $("classroom-notes-chunk"), previous = select.value;
    select.replaceChildren();
    for (const entry of index.entries) {
      const option = document.createElement("option"); option.value = String(entry.sequence);
      option.textContent = `第 ${entry.sequence + 1} 段 · ${client.labels[entry.state]}`; select.append(option);
    }
    if (record.chunks[Number(previous)]) select.value = previous;
  }
  async function read(action, metadata = false) {
    if (!config || !record || queue?.active || reading || (!metadata && (asrBusy || searchBusy || translationBusy || liveBusy || summaryBusy || workspaceBusy))) return;
    const token = generation, owner = new AbortController(); controller = owner; reading = true; controls(); emit();
    const timer = setTimeout(() => owner.abort(), 60000);
    try { await action(owner, token); }
    catch (error) {
      if (generation === token && controller === owner) $("classroom-notes-status").textContent = owner.signal.aborted ? "等待已取消或超时，请刷新进度；已保存结果保留。" : error.message;
    } finally {
      clearTimeout(timer);
      if (controller === owner) { controller = null; reading = false; controls(); emit(); }
    }
  }
  function reader() { return new client.Queue(config, record, language(), () => {}); }
  async function refresh(message = "") {
    await read(async (owner, token) => {
      const value = client.index(record, language(), await reader().fetch(`/notes?language=${language()}`, {}, owner));
      if (generation !== token || owner.signal.aborted) return;
      index = value; summary(); $("classroom-notes-status").textContent += message;
    }, true);
  }
  async function open() {
    await read(async (owner, token) => {
      const sequence = Number($("classroom-notes-chunk").value), entry = index?.entries[sequence];
      current = null; $("classroom-notes-output").hidden = true;
      if (!entry || entry.state !== "completed") { $("classroom-notes-status").textContent = client.labels[entry?.state] || "请先刷新摘录进度。"; return; }
      const source = reader();
      const raw = await source.fetch(`/chunks/${sequence}/transcript?language=${language()}`, {}, owner);
      const value = await source.fetch(`/chunks/${sequence}/notes?language=${language()}`, {}, owner);
      await client.validate(record, language(), entry, value, raw, owner.signal);
      if (generation !== token || owner.signal.aborted) return;
      current = {transcript: raw, notes: value, language: language()};
      const result = value.result, list = $("classroom-excerpts-list"); list.replaceChildren();
      $("classroom-excerpts-source").textContent = raw.result.raw_text || "（未检测到语音文字）";
      $("classroom-excerpts-info").textContent = `第 ${sequence + 1} 段 · 可选原句 ${result.eligible_segment_count} 条 · 未入选 ${result.omitted_segment_count} 条。`;
      $("classroom-excerpts-warning").textContent = "原文和 ASR 时间未经人工核实；未入选内容不代表不重要。" +
        (result.warnings.includes("timestamp_recovery") ? " 时间戳经过恢复，请复核定位。" : "") +
        (!result.highlights.length ? " 此段没有可摘录原句；请查看原文。" : "");
      for (const highlight of result.highlights) {
        const row = document.createElement("div"), button = document.createElement("button"), text = document.createElement("p");
        row.className = "transcript-segment"; button.type = "button"; button.className = "secondary";
        button.textContent = `课堂 ${(value.start_sample / 16000 + highlight.start_seconds).toFixed(2)}–${(value.start_sample / 16000 + highlight.end_seconds).toFixed(2)} 秒 · 回听原句`;
        button.disabled = highlight.start_seconds > value.sample_count / 16000;
        const captureId = record.capture_id;
        button.addEventListener("click", () => window.dispatchEvent(new CustomEvent("classroom-play-request", {
          detail: {capture_id: captureId, sequence, seconds: highlight.start_seconds}
        })));
        text.textContent = highlight.text; row.append(button, text); list.append(row);
      }
      $("classroom-notes-output").hidden = false;
    });
  }
  async function exportFile(format) {
    await read(async (owner, token) => {
      const snapshot = structuredClone(record), selectedLanguage = language();
      const blob = await rawClient.exportFile(config, snapshot, selectedLanguage, format, owner.signal, "notes");
      if (format === "json") await client.validateExport(snapshot, selectedLanguage, JSON.parse(await blob.text()), owner.signal);
      if (generation !== token || owner.signal.aborted) return;
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = `classroom-excerpts-${snapshot.capture_id}-${selectedLanguage}.${format}`;
      document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      $("classroom-notes-status").textContent = "已下载原文摘录；未转录、未生成及空结果保留在文件中。音频单独下载。";
    });
  }
  $("classroom-extract").addEventListener("click", () => {
    if (!config || !record || queue?.active || reading || asrBusy || searchBusy || translationBusy || liveBusy || summaryBusy || workspaceBusy || record.state === "open") return;
    $("classroom-notes-output").hidden = true; current = null;
    const owner = new client.Queue(config, record, language(), value => {
      if (queue !== value) return;
      emit(); controls();
      $("classroom-notes-status").textContent = `已保存 ${value.entries.filter(e => e.state === "completed").length} 段摘录。${value.active ? "正在依序摘录，请保持页面打开。" : value.error || "处理结束。"}`;
      if (!value.active) { queue = null; void refresh(value.error ? ` 处理已停止：${value.error}` : ""); }
    });
    queue = owner; void owner.run(); controls();
  });
  $("classroom-notes-cancel").addEventListener("click", () => {
    if (queue?.active) {
      queue.cancel(); queue = null; emit(); controls();
      $("classroom-notes-status").textContent = "已停止等待及后续摘录；服务端当前结果可能继续保存，请刷新核查。";
    } else controller?.abort();
  });
  $("classroom-notes-refresh").addEventListener("click", () => void refresh());
  $("classroom-notes-open").addEventListener("click", () => void open());
  $("classroom-excerpts-chunk-json").addEventListener("click", () => {
    if (!current || reading || queue?.active) return;
    const payload = {schema_version: "1", kind: "classroom_extractive_chunk", capture: record,
      requested_language: current.language, transcript: current.transcript, notes: current.notes};
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload)], {type: "application/json"})), link = document.createElement("a");
    link.href = url; link.download = `classroom-excerpts-${record.capture_id}-${current.notes.sequence}-${current.language}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("classroom-excerpts-json").addEventListener("click", () => void exportFile("json"));
  $("classroom-excerpts-txt").addEventListener("click", () => void exportFile("txt"));
  window.addEventListener("classroom-snapshot", event => {
    reset(); record = event.detail ? structuredClone(event.detail) : null; index = null;
    $("classroom-notes-panel").hidden = !record;
    if (record && config) void refresh(); controls();
  });
  $("classroom-language").addEventListener("change", () => { reset(); index = null; void refresh(); });
  window.addEventListener("classroom-transcription-state", event => {
    asrBusy = !!event.detail; controls(); if (!asrBusy && config && record && !reading && !queue?.active && !workspaceBusy) void refresh();
  });
  window.addEventListener("classroom-translation-state", event => { translationBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-search-state", event => { searchBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-workspace-busy", event => { workspaceBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-live-state", event => { liveBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-summary-state", event => { summaryBusy = !!event.detail; controls(); });
  window.addEventListener("pagehide", () => { reset(); record = null; index = null; });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error(); const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin) throw new Error();
      config = value; if (record) void refresh();
    } catch { $("classroom-notes-status").textContent = "无法读取摘录配置，请刷新页面。"; }
    controls();
  })();
})();


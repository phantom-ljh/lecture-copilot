"use strict";
(() => {
  const $ = id => document.getElementById(id), client = window.LectureClassroomSummaryClient;
  let config = null, record = null, index = null, current = null, queue = null, controller = null, generation = 0;
  const blockers = new Map(), language = () => $("classroom-language").value;
  const busy = () => !!queue?.active || !!controller, blocked = () => [...blockers.values()].some(Boolean);
  function emit() { window.dispatchEvent(new CustomEvent("classroom-summary-state", {detail: busy()})); }
  function controls() {
    const disabled = busy() || blocked() || !record || record.state === "open";
    $("classroom-summarize").disabled = disabled || !config?.summary_available || !index?.entries.some(e => e.state === "pending");
    for (const id of ["classroom-summary-refresh", "classroom-summary-window", "classroom-summary-open", "classroom-summary-export"]) $(id).disabled = disabled;
    $("classroom-summary-download").disabled = disabled || !current;
    $("classroom-summary-cancel").hidden = !busy();
    $("classroom-language").disabled ||= busy();
  }
  function clear() {
    generation++; queue?.cancel(); queue = null; controller?.abort(); controller = null; current = null;
    $("classroom-summary-output").hidden = true; emit();
  }
  function progress(message = "") {
    const select = $("classroom-summary-window"), previous = select.value; select.replaceChildren();
    const counts = {};
    for (const entry of index.entries) {
      counts[entry.state] = (counts[entry.state] || 0) + 1;
      const option = document.createElement("option"); option.value = String(entry.end_sequence);
      option.textContent = `音频段 ${Math.floor(entry.end_sequence / 4) * 4 + 1}–${entry.end_sequence + 1} · ${client.labels[entry.state]}`;
      select.append(option);
    }
    if (index.entries.some(e => String(e.end_sequence) === previous)) select.value = previous;
    $("classroom-summary-status").textContent = Object.entries(counts).map(([s, n]) => `${client.labels[s]} ${n} 窗`).join("；") + message
      + (!config.summary_available ? " 本地摘要模型未配置，已有摘要仍可查看与下载。" : "");
  }
  async function read(action, metadata = false) {
    if (!config || !record || busy() || (!metadata && blocked())) return;
    const owner = new AbortController(), token = generation; controller = owner; controls(); emit();
    try { await action(owner.signal, token); }
    catch (error) { if (token === generation) $("classroom-summary-status").textContent = owner.signal.aborted ? "已停止等待，可刷新核查已保存摘要。" : error.message; }
    finally { if (controller === owner) { controller = null; controls(); emit(); } }
  }
  function refresh(message = "") {
    return read(async (signal, token) => {
      const value = client.index(record, language(), await client.request(config, record, `/summaries?language=${language()}`, {}, signal));
      if (token !== generation || signal.aborted) return; index = value; progress(message);
    }, true);
  }
  function render(value) {
    current = value; $("classroom-summary-output").hidden = false;
    const first = value.source.sources[0], last = value.source.sources.at(-1);
    $("classroom-summary-info").textContent = `课堂 ${(first.start_sample / 16000).toFixed(2)}–${((last.start_sample + last.sample_count) / 16000).toFixed(2)} 秒 · ${value.output.engine} / ${value.output.model_name}`;
    const list = $("classroom-summary-points"); list.replaceChildren();
    client.appendEvidenceReview(list, value);
    if (!value.output.draft.points.length) list.textContent = "此窗口的已保存识别结果无可总结文字；不能证明录音中没有声音。";
    for (const point of value.output.draft.points) {
      const item = document.createElement("article"), text = document.createElement("p"); text.textContent = point.text; item.append(text);
      for (const id of point.citations) {
        const source = value.source.segments.find(s => s.id === id), block = document.createElement("blockquote"), button = document.createElement("button");
        block.textContent = source.text; button.type = "button"; button.className = "secondary";
        button.textContent = `原句 ${id} · 课堂 ${(record.chunks[source.sequence].start_sample / 16000 + source.start_seconds).toFixed(2)} 秒 · 回听`;
        button.addEventListener("click", () => window.dispatchEvent(new CustomEvent("classroom-play-request", {detail: {
          capture_id: record.capture_id, sequence: source.sequence, seconds: source.start_seconds}})));
        item.append(button, block);
      }
      list.append(item);
    }
  }
  function download(value, suffix) {
    const object = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: "application/json"})), link = document.createElement("a");
    link.href = object; link.download = `classroom-${record.capture_id}-${language()}-${suffix}.json`; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(object), 1000);
  }
  $("classroom-summarize").addEventListener("click", () => {
    if ($("classroom-summarize").disabled) return; clear();
    const owner = new client.Queue(config, record, language(), value => {
      if (queue !== value) return; controls(); emit();
      $("classroom-summary-status").textContent = `已核查摘要 ${value.completed} 窗。${value.active ? "正在依序生成…" : value.error || "处理结束。"}`;
      if (!value.active) { queue = null; void refresh(value.error ? ` 处理已停止：${value.error}` : ""); }
    });
    queue = owner; void owner.run(); controls();
  });
  $("classroom-summary-refresh").addEventListener("click", () => void refresh());
  $("classroom-summary-cancel").addEventListener("click", () => { clear(); controls(); $("classroom-summary-status").textContent = "已停止等待及后续摘要；服务端当前任务可能继续保存，请刷新核查。"; });
  $("classroom-summary-open").addEventListener("click", () => void read(async (signal, token) => {
    current = null; $("classroom-summary-output").hidden = true;
    const end = Number($("classroom-summary-window").value), entry = index?.entries.find(e => e.end_sequence === end);
    if (entry?.state !== "completed") throw new Error("此窗口尚无已保存摘要。");
    const value = await client.request(config, record, `/summaries/${end}?language=${language()}`, {}, signal);
    if (value.summary_sha256 !== entry.summary_sha256 || value.output?.input_sha256 !== entry.input_sha256 || value.end_sequence !== end) throw new Error("摘要回执已改变。");
    await client.checked(config, record, language(), value, signal);
    if (token === generation && !signal.aborted) render(value);
  }));
  $("classroom-summary-window").addEventListener("change", () => {
    current = null; $("classroom-summary-output").hidden = true; controls();
  });
  $("classroom-summary-download").addEventListener("click", () => { if (current) download(current, `summary-${current.end_sequence}`); });
  $("classroom-summary-export").addEventListener("click", () => void read(async (signal, token) => {
    const value = await client.request(config, record, `/summaries/export?language=${language()}`, {}, signal, 32 * 1024 * 1024);
    if (value.kind !== "classroom_cited_summaries" || value.schema_version !== "1" || value.requested_language !== language()
      || JSON.stringify(value.capture) !== JSON.stringify(record) || !Array.isArray(value.entries)) throw new Error("摘要导出来源不一致。");
    client.index(record, language(), {capture_id: record.capture_id, language: language(), chunk_count: record.chunk_count, window_chunks: 4,
      entries: value.entries.map(e => e.status)});
    for (const entry of value.entries) {
      if (entry.status.state === "completed") {
        client.metadata(record, language(), entry.summary);
        if (entry.summary.end_sequence !== entry.status.end_sequence || entry.summary.summary_sha256 !== entry.status.summary_sha256
          || entry.summary.output.input_sha256 !== entry.status.input_sha256) throw new Error("摘要导出回执不一致。");
      } else if (entry.summary !== null) throw new Error("摘要导出进度不一致。");
    }
    if (token === generation && !signal.aborted) download(value, "summaries");
  }));
  window.addEventListener("classroom-snapshot", event => {
    clear(); record = event.detail ? structuredClone(event.detail) : null; index = null;
    $("classroom-summary-panel").hidden = !record; if (record && config) void refresh(); controls();
  });
  $("classroom-language").addEventListener("change", () => { clear(); index = null; void refresh(); });
  for (const event of ["classroom-workspace-busy", "classroom-transcription-state", "classroom-translation-state", "classroom-notes-state", "classroom-search-state", "classroom-live-state"]) {
    window.addEventListener(event, value => {
      blockers.set(event, !!value.detail); controls();
      if (event === "classroom-transcription-state" && !value.detail && record && config && !busy()) void refresh();
    });
  }
  window.addEventListener("pagehide", () => { clear(); record = null; index = null; });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)}); if (!response.ok) throw new Error();
      const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin
        || !Number.isFinite(value.summary_timeout_seconds) || value.summary_timeout_seconds < 10 || value.summary_timeout_seconds > 300) throw new Error();
      config = value; if (record) void refresh();
    } catch { $("classroom-summary-status").textContent = "无法读取摘要配置，请刷新页面。"; }
    controls();
  })();
})();

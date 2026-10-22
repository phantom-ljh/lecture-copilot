"use strict";
(() => {
  let summaryBusy = false, liveBusy = false;
  const $ = id => document.getElementById(id), client = window.LectureClassroomTranscriptClient;
  let config = null, record = null, index = null, queue = null, generation = 0, controller = null;
  let course = null;
  let workspaceBusy = false, reading = false, sequence = 0, segmentPage = 0, current = null;
  let subtitleBundle = null, exportController = null, notesBusy = false, searchBusy = false, translationBusy = false;
  const language = () => $("classroom-language").value;
  function controls() {
    const active = !!queue?.active || !!exportController || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy;
    $("classroom-transcribe").disabled = !record?.chunk_count || record.state === "open" || !config?.asr_available || workspaceBusy || reading || active || !index;
    $("classroom-bind-hints").disabled = active || reading || workspaceBusy || !course || !record?.chunk_count
      || record.state === "open" || !index || index.decoding_locked || language() !== "en";
    const hints = record?.decoding_hints;
    $("classroom-hints-info").textContent = hints
      ? `英语识别已固定 ${hints.course.course_name} · 版本 ${hints.course.course_version} · ${hints.phrases.length} 个术语（${hints.phrases.map(item => item.text).join("、")}）。刷新续跑仍使用此配置；其他语言不用此提示。`
      : index?.decoding_locked ? "本堂课英语识别已固定为不使用课件术语，后续片段保持同一配置。"
      : course ? `可绑定当前课程：${course.course_name} · 版本 ${course.course_version}。开始英文识别后配置锁定。`
      : "先打开已保存并确认术语的课程，才可绑定。未绑定时默认不使用课件提示。";
    $("classroom-language").disabled = active;
    $("classroom-transcribe-cancel").hidden = !queue?.active;
    for (const id of ["classroom-export-json", "classroom-export-txt", "classroom-export-srt", "classroom-export-vtt"]) $(id).disabled = !record || record.state === "open" || active || workspaceBusy || reading;
    $("classroom-export-cancel").hidden = !exportController;
    $("classroom-subtitle-audit").disabled = !subtitleBundle || active || workspaceBusy || reading;
    $("classroom-transcript-refresh").disabled = !record || active || workspaceBusy || reading;
    for (const id of ["classroom-text-prev", "classroom-text-next", "classroom-text-open"]) $(id).disabled = !record || active || reading || workspaceBusy;
    $("classroom-text-prev").disabled ||= sequence === 0;
    $("classroom-text-next").disabled ||= !record || sequence >= record.chunk_count - 1;
    $("classroom-text-chunk").disabled = active || reading || workspaceBusy || !record?.chunk_count;
    $("classroom-transcript-download").disabled = !current || reading;
    $("classroom-segments-prev").disabled = !current || segmentPage === 0;
    $("classroom-segments-next").disabled = !current || (segmentPage + 1) * 50 >= current.result.segments.length;
  }
  function invalidate() { subtitleBundle = null; generation++; controller?.abort(); exportController?.abort(); exportController = null; controller = null; reading = false; current = null; segmentPage = 0; $("classroom-transcript-output").hidden = true; }
  function stopQueue() {
    queue?.cancel(); queue = null;
    window.dispatchEvent(new CustomEvent("classroom-transcription-state", {detail: false}));
  }
  function rebuildChoices() {
    const select = $("classroom-text-chunk"); select.replaceChildren();
    for (const chunk of record.chunks) {
      const option = document.createElement("option"); option.value = chunk.sequence;
      option.textContent = `第 ${chunk.sequence + 1} 段 · ${(chunk.start_sample / 16000).toFixed(2)} 秒起 · ${index?.completed.some(item => item.sequence === chunk.sequence) ? "已有文字" : "未转录"}`;
      select.append(option);
    }
    select.value = String(sequence);
  }
  async function get(path, owner) {
    const response = await fetch(`${config.captures_url}/${record.capture_id}${path}`, {signal: owner.signal, cache: "no-store", redirect: "error"});
    if (!response.ok) throw new Error(`读取转录失败（${response.status}），请刷新确认。`);
    return response.json();
  }
  async function read(action) {
    if (!record || !config || queue?.active) return;
    invalidate(); reading = true; const currentGeneration = generation, owner = new AbortController(); controller = owner; controls();
    const timer = setTimeout(() => owner.abort(), 15000);
    try { await action(owner, currentGeneration); }
    catch (error) {
      if (generation === currentGeneration) $("classroom-text-status").textContent = owner.signal.aborted ? "读取等待已停止或超时，可刷新确认。" : error.message;
    } finally {
      clearTimeout(timer);
      if (generation === currentGeneration) { reading = false; controller = null; controls(); }
    }
  }
  async function refresh(message = "") {
    index = null;
    await read(async (owner, token) => {
      const value = client.index(record, language(), await get(`/transcripts?language=${language()}`, owner));
      if (generation !== token || owner.signal.aborted) return;
      index = value; rebuildChoices();
      $("classroom-text-status").textContent = `已有 ${index.completed.length} / ${record.chunk_count} 段文字。${message}${record.state === "open" ? "请先停止录制，或将未确认结束的录制标记为中断。" : "点击生成可依序处理缺失片段，已保存结果会复用。"}`;
    });
  }
  function renderSegments() {
    if (!current) return;
    const list = $("classroom-text-segments"); list.replaceChildren(); const chunk = record.chunks[current.sequence];
    const segments = current.result.segments;
    for (let i = segmentPage * 50; i < Math.min(segments.length, (segmentPage + 1) * 50); i++) {
      const segment = segments[i], row = document.createElement("div"); row.className = "transcript-segment";
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary";
      button.textContent = `课堂 ${(chunk.start_sample / 16000 + segment.start_seconds).toFixed(2)}–${(chunk.start_sample / 16000 + segment.end_seconds).toFixed(2)} 秒 · 回听本段`;
      button.disabled = segment.start_seconds > chunk.sample_count / 16000;
      button.addEventListener("click", () => window.dispatchEvent(new CustomEvent("classroom-play-request", {
        detail: {capture_id: record.capture_id, sequence: current.sequence, seconds: segment.start_seconds}
      })));
      const text = document.createElement("p"); text.textContent = segment.text;
      row.append(button, text); list.append(row);
    }
    $("classroom-segments-info").textContent = `${segments.length} 个原始片段 · 第 ${segmentPage + 1} 页，每页最多 50 个。时间来自原始 ASR；超出音频范围的起点不能回听。`;
    controls();
  }
  async function openText() {
    await read(async (owner, token) => {
      sequence = Number($("classroom-text-chunk").value);
      if (!Number.isInteger(sequence) || !record.chunks[sequence]) return;
      if (!index?.completed.some(item => item.sequence === sequence)) {
        $("classroom-text-status").textContent = `第 ${sequence + 1} 段尚未保存转录，原音频可回放。`; return;
      }
      const value = client.result(record, language(), await get(`/chunks/${sequence}/transcript?language=${language()}`, owner));
      if (generation !== token || owner.signal.aborted) return;
      if (value.sequence !== sequence || value.result_sha256 !== index.completed.find(item => item.sequence === sequence).result_sha256) throw new Error("本段转录回执不一致。");
      current = value; segmentPage = 0;
      $("classroom-transcript-output").hidden = false;
      $("classroom-raw-text").textContent = value.result.raw_text || "（未检测到语音文字）";
      $("classroom-raw-info").textContent = `第 ${sequence + 1} 段 · ${value.result.engine} / ${value.result.model_name} · 检测语言 ${value.result.language} · 原始识别，尚未自动纠错。${value.result.decoding_hints ? ` 使用固定课程术语（版本 ${value.result.decoding_hints.course.course_version}）。` : ""}${value.result.timestamp_recovery ? " 已进行时间戳恢复；下载中保留被拒绝的原始结果。" : ""}`;
      renderSegments(); $("classroom-text-status").textContent = `第 ${sequence + 1} 段原始转录已恢复。`;
    });
  }
  window.addEventListener("course-snapshot", event => { course = event.detail ? structuredClone(event.detail) : null; controls(); });
  $("classroom-bind-hints").addEventListener("click", () => {
    if ($("classroom-bind-hints").disabled) return;
    const selected = structuredClone(record), binding = structuredClone(course);
    void read(async (owner, token) => {
      const response = await fetch(`${config.captures_url}/${selected.capture_id}/decoding-hints`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({course_id: binding.course_id, course_version: binding.course_version, hint_items: window.LectureCourseHintPicker.selection(binding)}),
        signal: owner.signal, cache: "no-store", redirect: "error",
      });
      if (!response.ok) throw new Error(response.status === 409 ? "课堂配置已锁定或课程版本已变化，请重新打开录制及课程。"
        : response.status === 422 ? "所选术语无效、重复或超出预算，请检查“更多选项”中的术语范围。" : "绑定失败，请重新打开录制核查是否已保存。");
      const value = await response.json();
      if (generation !== token || owner.signal.aborted) return;
      if (value.capture_id !== selected.capture_id || !value.decoding_hints
        || value.decoding_hints.course.course_id !== binding.course_id
        || value.decoding_hints.course.course_version !== binding.course_version
        || value.decoding_hints.course.content_fingerprint !== binding.content_fingerprint
        || JSON.stringify(value.chunks) !== JSON.stringify(selected.chunks)) throw new Error("术语绑定来源不一致，请重新打开录制。");
      window.dispatchEvent(new CustomEvent("classroom-decoding-bound", {detail: value}));
    });
  });
  window.addEventListener("classroom-snapshot", event => {
    stopQueue(); invalidate(); index = null; record = event.detail ? structuredClone(event.detail) : null; sequence = 0;
    $("classroom-export-status").textContent = "";
    $("classroom-transcription-panel").hidden = !record;
    if (record) { rebuildChoices(); if (config) void refresh(); }
    controls();
  });
  window.addEventListener("classroom-notes-state", event => { notesBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-translation-state", event => { translationBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-search-state", event => { searchBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-workspace-busy", event => { workspaceBusy = !!event.detail; controls(); });
  $("classroom-transcribe").addEventListener("click", () => {
    if (!record || !config || queue?.active || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || workspaceBusy || reading || !index || record.state === "open") return;
    invalidate();
    const owner = new client.Queue(config, record, language(), value => {
      if (queue !== value) return;
      window.dispatchEvent(new CustomEvent("classroom-transcription-state", {detail: value.active}));
      $("classroom-text-status").textContent = `已确认保存 ${value.completed.size} / ${record.chunk_count} 段文字。${value.active ? "正在依序识别，请保持页面打开。" : value.error || "处理结束；可打开各段原文。"}`;
      controls();
      if (!value.active) { queue = null; void refresh(value.error ? `处理已停止：${value.error} ` : ""); }
    });
    queue = owner; void owner.run(); controls();
  });
  $("classroom-transcribe-cancel").addEventListener("click", () => {
    stopQueue(); controls(); $("classroom-text-status").textContent = "已停止等待及后续识别。服务端当前片段可能继续并保存，请刷新进度核查。";
  });
  $("classroom-language").addEventListener("change", () => { stopQueue(); index = null; void refresh(); });
  $("classroom-transcript-refresh").addEventListener("click", () => void refresh());
  async function exportClass(format) {
    if (!record || !config || record.state === "open" || queue?.active || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || exportController || workspaceBusy || reading) return;
    const snapshot = structuredClone(record), selectedLanguage = language(), token = generation;
    const owner = new AbortController(); exportController = owner;
    if (["srt", "vtt"].includes(format)) subtitleBundle = null;
    controls();
    const timer = setTimeout(() => owner.abort(), 60000);
    $("classroom-export-status").textContent = "正在读取已保存结果，不会调用识别模型。";
    try {
      const subtitles = ["srt", "vtt"].includes(format);
      let blob = await client.exportFile(config, snapshot, selectedLanguage, subtitles ? "json" : format, owner.signal);
      let bundle = null;
      if (subtitles) {
        bundle = window.LectureClassroomSubtitles.build(snapshot, selectedLanguage, JSON.parse(await blob.text()));
        blob = new Blob([bundle[format]], {type: format === "vtt" ? "text/vtt" : "application/x-subrip"});
      }
      if (generation !== token || exportController !== owner || owner.signal.aborted) return;
      if (bundle) subtitleBundle = {json: bundle.json, filename: `classroom-${snapshot.capture_id}-${selectedLanguage}-subtitles.json`};
      const object = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = object; link.download = `classroom-${snapshot.capture_id}-${selectedLanguage}.${format}`;
      document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(object), 1000);
      $("classroom-export-status").textContent = bundle ? `已下载 ${bundle.cue_count} 条原文字幕；省略 ${bundle.omitted_count} 个片段，${bundle.missing_count} 段尚未转录。请下载字幕来源清单核查。` : "已下载整堂课已保存文字；未转录片段与中断状态保留在文件中。音频请单独下载。";
    } catch (error) {
      if (generation === token && exportController === owner) $("classroom-export-status").textContent = owner.signal.aborted ? "导出等待已取消或超时，可重新下载。" : error.message;
    } finally {
      clearTimeout(timer);
      if (exportController === owner) { exportController = null; controls(); }
    }
  }
  $("classroom-export-json").addEventListener("click", () => void exportClass("json"));
  $("classroom-export-txt").addEventListener("click", () => void exportClass("txt"));
  $("classroom-export-srt").addEventListener("click", () => void exportClass("srt"));
  $("classroom-export-vtt").addEventListener("click", () => void exportClass("vtt"));
  $("classroom-subtitle-audit").addEventListener("click", () => {
    if (!subtitleBundle || exportController || reading || workspaceBusy || queue?.active || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy) return;
    const object = URL.createObjectURL(new Blob([subtitleBundle.json], {type: "application/json"})), link = document.createElement("a");
    link.href = object; link.download = subtitleBundle.filename;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(object), 1000);
  });
  $("classroom-export-cancel").addEventListener("click", () => exportController?.abort());
  $("classroom-text-open").addEventListener("click", () => void openText());
  $("classroom-text-prev").addEventListener("click", () => { sequence--; $("classroom-text-chunk").value = String(sequence); void openText(); });
  $("classroom-text-next").addEventListener("click", () => { sequence++; $("classroom-text-chunk").value = String(sequence); void openText(); });
  $("classroom-segments-prev").addEventListener("click", () => { segmentPage--; renderSegments(); });
  $("classroom-segments-next").addEventListener("click", () => { segmentPage++; renderSegments(); });
  $("classroom-transcript-download").addEventListener("click", () => {
    if (!current) return;
    const object = URL.createObjectURL(new Blob([JSON.stringify({schema_version: "1", transcript: current}, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = object; link.download = `classroom-text-${record.capture_id}-${current.sequence}-${language()}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(object), 1000);
  });
  window.addEventListener("classroom-live-state", event => { liveBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-summary-state", event => { summaryBusy = !!event.detail; controls(); });
  window.addEventListener("pagehide", () => { stopQueue(); invalidate(); record = null; index = null; });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error(); const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin
        || !Number.isFinite(value.asr_timeout_seconds) || value.asr_timeout_seconds < 10 || value.asr_timeout_seconds > 600) throw new Error();
      config = value; if (record) void refresh();
    } catch { $("classroom-text-status").textContent = "无法检查转录配置，请刷新页面。"; }
    controls();
  })();
})();


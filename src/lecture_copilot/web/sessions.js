"use strict";
(() => {
  const $ = id => document.getElementById(id);
  let config = null, source = null, translation = null, notes = null, selected = null;
  let busy = false, controller = null, generation = 0, offset = 0, total = 0;
  let pending = null, savedKey = null, importCandidate = null;
  let audioInfo = null;
  const MAX_IMPORT_BYTES = 12 * 1024 * 1024;
  const status = text => { $("session-status").textContent = text; };
  function candidate() {
    if (!source) return null;
    return {title: $("session-title").value.trim(), bundle: {schema_version: "1",
      source_transcript: source,
      translation: $("session-include-translation").checked ? translation : null,
      notes: $("session-include-notes").checked ? notes : null}};
  }
  function controls() {
    const draft = candidate();
    $("session-import-file").disabled = busy || !config;
    $("session-import-omit-links").disabled = busy || !config;
    $("session-import").disabled = busy || !config || !importCandidate || importCandidate.saved;
    $("session-save").disabled = busy || !config || !draft?.title || JSON.stringify(draft) === savedKey;
    $("session-include-translation").disabled = !translation;
    $("session-include-notes").disabled = !notes;
    $("session-open").disabled = busy || !config || !$("session-list").value;
    for (const id of ["session-restore", "session-download", "session-rename", "session-delete"]) $(id).disabled = busy || !selected;
    const audioSource = selected?.bundle.source_transcript.source;
    $("session-audio-save").disabled = busy || !config || !selected || audioInfo?.stored
      || !window.LectureRecorder.audioFor(audioSource);
    $("session-audio-refresh").disabled = busy || !config || !selected;
    $("session-audio-load").disabled = busy || !config || !audioInfo?.stored
      || !window.LectureRecorder.canAttachStoredAudio(audioSource);
    $("session-search-button").disabled = busy || !config;
    $("session-query").disabled = busy; $("session-list").disabled = busy;
    $("session-prev").disabled = busy || !config || offset === 0;
    $("session-next").disabled = busy || !config || offset + 20 >= total;
    $("session-cancel").hidden = !busy;
    $("session-capture-info").textContent = source
      ? `当前完整转录：${source.duration_seconds.toFixed(1)} 秒${translation ? " · 含中文译文" : ""}${notes ? " · 含原文摘录" : ""}`
      : "等待完整录音转录；暂定字幕不会自动存档。";
  }
  window.addEventListener("transcript-snapshot", e => {
    source = e.detail ? structuredClone(e.detail) : null; translation = null; notes = null;
    if (source && !$("session-title").value.trim()) $("session-title").value = `${source.course?.course_name || "课堂记录"} ${new Date().toLocaleString()}`.slice(0, 200);
    controls();
  });
  window.addEventListener("translation-snapshot", e => { translation = e.detail ? structuredClone(e.detail) : null; controls(); });
  window.addEventListener("notes-snapshot", e => { notes = e.detail ? structuredClone(e.detail) : null; controls(); });
  window.addEventListener("audio-availability", controls);
  for (const id of ["session-title", "session-include-translation", "session-include-notes", "session-list"]) $(id).addEventListener("input", controls);
  async function request(path, options, signal) {
    const response = await fetch(config.sessions_url + path, {...options, signal, cache: "no-store"});
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    if (!response.ok) throw new Error({404: "存档或关联课程已不存在。导入旧备份时，可明确选择移除课件关联后重试。", 409: "版本已变化或存档标识冲突，请重新打开。课件关联过期时，保存可取消包含摘录；导入可选择移除课件关联。", 413: "存档空间或内容超过上限，请导出并清理旧存档。", 422: "存档与来源校验失败，未保存；请重新生成对应结果。", 500: "存档完整性校验失败，未打开内容。", 503: "本地存档暂不可用，请稍后重试。"}[response.status] || "存档请求失败，请重试。");
    if (response.status === 204) return null;
    const data = await response.json();
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return data;
  }
  async function validate(record, id, signal) {
    const s = record?.bundle?.source_transcript;
    if (record?.session_id !== id || !Number.isInteger(record.version) || record.version < 1
      || typeof record.title !== "string" || record.bundle.schema_version !== "1"
      || !s || !Array.isArray(s.segments) || s.raw_text !== s.segments.map(v => v.text).join("")
      || !Number.isFinite(s.duration_seconds) || s.duration_seconds <= 0 || s.duration_seconds > 300
      || !/^[a-f0-9]{64}$/.test(s.source?.sha256)) throw new Error("存档来源校验失败。");
    let previous = 0;
    if (s.segments.length > 5000 || typeof s.raw_text !== "string" || Array.from(s.raw_text).length > 200000
      || typeof s.source.filename !== "string" || !Number.isInteger(s.source.size_bytes)
      || s.source.size_bytes <= 0 || s.source.size_bytes > 16 * 1024 * 1024
      || s.corrected_text != null || s.segments.some(segment => {
        const invalid = typeof segment.text !== "string" || Array.from(segment.text).length > 10000
          || !Number.isFinite(segment.start_seconds) || !Number.isFinite(segment.end_seconds)
          || segment.start_seconds < previous || segment.end_seconds < segment.start_seconds
          || segment.end_seconds > s.duration_seconds + 1;
        previous = segment.start_seconds; return invalid;
      })) throw new Error("存档原始片段校验失败。");
    if (record.bundle.translation && s.language !== "en") throw new Error("存档译文语言校验失败。");
    if (record.bundle.translation) await window.LectureTranslationClient.validate(record.bundle.translation, s.raw_text, signal);
    const n = record.bundle.notes;
    if (n) await window.LectureNotesClient.validate(n, {transcript:s, request_id:n.request_id,
      time_range:n.time_range, max_highlights:12, link_course:!!n.course_links}, signal);
    return record;
  }
  async function run(action) {
    if (busy || !config) return;
    const owner = new AbortController(), current = ++generation;
    controller = owner; busy = true; controls();
    const timer = setTimeout(() => { if (current === generation) cancel("存档等待超时。写入可能已完成；保存可安全重试，改名或删除请先刷新。"); }, 15000);
    try { await action(owner.signal, () => current === generation); }
    catch (error) { if (current === generation) status(error.message || "存档操作失败。"); }
    finally { clearTimeout(timer); if (current === generation) { busy = false; controller = null; controls(); } }
  }
  function cancel(message) {
    generation++; controller?.abort(); controller = null; busy = false; controls(); status(message);
  }
  async function list(signal, current) {
    const q = $("session-query").value.trim();
    const data = await request(`?q=${encodeURIComponent(q)}&limit=20&offset=${offset}`, {}, signal);
    if (!current()) return;
    if (!Array.isArray(data.items) || !Number.isInteger(data.total)) throw new Error("存档列表校验失败。");
    total = data.total;
    $("session-list").replaceChildren(new Option("选择课堂存档…", ""));
    for (const item of data.items) $("session-list").append(new Option(`${item.title} · ${item.course_name || "未关联课程"} · ${new Date(item.updated_at).toLocaleString()}`, item.session_id));
    $("session-page").textContent = total ? `共 ${total} 条 · 第 ${Math.floor(offset / 20) + 1} 页` : "没有符合条件的存档。";
  }
  function show(record) {
    selected = record;
    audioInfo = null;
    $("session-audio-info").textContent = "原音频独立保存，JSON 导出不包含音频。可检查附件状态。";
    $("session-preview").hidden = false;
    $("session-preview-title").textContent = record.title;
    $("session-rename-title").value = record.title;
    const b = record.bundle;
    $("session-preview-info").textContent = `版本 ${record.version} · ${b.source_transcript.course?.course_name || "未关联课程"} · ${b.source_transcript.duration_seconds.toFixed(1)} 秒 · 保存于 ${new Date(record.created_at).toLocaleString()}。原音频为可选的独立附件。`;
    $("session-preview-source").textContent = b.source_transcript.raw_text;
    $("session-preview-translation").textContent = b.translation?.translated_text || "未保存译文。";
    if (b.translation?.chunks.some(c => c.decode_recovery === "punctuation_split_after_decode_limit")) {
      $("session-preview-info").textContent += "译文已分句恢复，请核对术语和句意。";
    }
    $("session-preview-notes").textContent = b.notes ? b.notes.highlights.map(h => `${h.start_seconds.toFixed(1)}–${h.end_seconds.toFixed(1)} 秒：${h.text}`).join("\n\n") : "未保存摘录。";
    controls();
  }
  $("session-save").addEventListener("click", () => {
    const draft = candidate(); if (!draft?.title) return;
    const key = JSON.stringify(draft);
    if (pending?.key !== key) pending = {key, payload: {...draft, session_id: crypto.randomUUID()}};
    const attempt = structuredClone(pending);
    void run(async (signal, current) => {
      status("正在保存完整课堂记录…");
      const data = await validate(await request("", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(attempt.payload)}, signal), attempt.payload.session_id, signal);
      if (!current()) return;
      savedKey = key; show(data); status("课堂存档已保存。需要音频时，请明确点击保存原音频；也可单独下载备份。");
      offset = 0; await list(signal, current);
    });
  });
  $("session-import-file").addEventListener("change", () => {
    const file = $("session-import-file").files[0];
    importCandidate = null; $("session-import-info").textContent = "尚未选择有效存档。";
    if (!file) { controls(); return; }
    if (!file.size || file.size > MAX_IMPORT_BYTES) { status("请选择非空、最多 12 MiB 的 JSON 存档文件。"); controls(); return; }
    void run(async (signal, current) => {
      const bytes = await file.arrayBuffer();
      if (!current()) return;
      let archive;
      try { archive = JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes)); }
      catch { throw new Error("文件不是有效的 UTF-8 JSON 存档。"); }
      if (typeof archive?.session_id !== "string" || !/^[0-9a-f-]{36}$/i.test(archive.session_id)
        || typeof archive.created_at !== "string" || !Number.isFinite(Date.parse(archive.created_at))
        || typeof archive.updated_at !== "string" || !Number.isFinite(Date.parse(archive.updated_at))) throw new Error("请选择完整课堂存档 JSON；普通转录或摘录导出不能作为存档导入。");
      const preview = structuredClone(archive);
      if ($("session-import-omit-links").checked && preview.bundle?.notes) preview.bundle.notes.course_links = null;
      await validate(preview, archive.session_id, signal);
      if (!current()) return;
      importCandidate = {file, archive, requestId:crypto.randomUUID(), saved:false};
      $("session-import-info").textContent = `${archive.title} · 原存档版本 ${archive.version} · ${archive.bundle.source_transcript.duration_seconds.toFixed(1)} 秒 · 原保存时间 ${new Date(archive.created_at).toLocaleString()}`;
      status("文件初步校验完成。点击导入后将上传到本地服务，再次核查来源并保存新副本。");
    });
  });
  $("session-import-omit-links").addEventListener("change", () => {
    if (importCandidate) { importCandidate.requestId = crypto.randomUUID(); importCandidate.saved = false; }
    controls();
  });
  function preserves(expected, actual) {
    if (Array.isArray(expected)) return Array.isArray(actual) && expected.length === actual.length && expected.every((v, i) => preserves(v, actual[i]));
    if (expected !== null && typeof expected === "object") return actual !== null && typeof actual === "object" && Object.keys(expected).every(k => Object.hasOwn(actual, k) && preserves(expected[k], actual[k]));
    return expected === actual;
  }
  $("session-import").addEventListener("click", () => {
    if (!importCandidate || importCandidate.saved || busy) return;
    const attempt = importCandidate, omit = $("session-import-omit-links").checked;
    void run(async (signal, current) => {
      const body = new FormData(); body.append("file", attempt.file); body.append("session_id", attempt.requestId);
      body.append("omit_course_links", String(omit));
      status("正在验证并导入课堂存档…");
      const data = await validate(await request("/import", {method:"POST", body}, signal), attempt.requestId, signal);
      if (!current()) return;
      const expected = structuredClone(attempt.archive.bundle);
      if (omit && expected.notes) expected.notes.course_links = null;
      if (data.title !== attempt.archive.title || !preserves(expected, data.bundle)) throw new Error("导入返回内容与文件不一致，未打开结果。保存可能已完成，请核查本地存档。");
      attempt.saved = true; show(data); offset = 0;
      status(omit ? "已导入新存档，课件关联已按选择移除；原文件未改变。" : "已导入新存档；原文件和已有存档保留。可恢复到工作区继续处理。");
      await list(signal, current);
    });
  });
  $("session-search-form").addEventListener("submit", event => { event.preventDefault(); offset = 0; void run(list); });
  $("session-prev").addEventListener("click", () => { offset = Math.max(0, offset - 20); void run(list); });
  $("session-next").addEventListener("click", () => { offset += 20; void run(list); });
  $("session-open").addEventListener("click", () => {
    const id = $("session-list").value;
    void run(async (signal, current) => {
      const data = await validate(await request(`/${id}`, {}, signal), id, signal);
      if (current()) { show(data); status("存档已打开。可导出，或恢复到工作区继续处理。"); }
    });
  });
  $("session-restore").addEventListener("click", () => {
    if (!selected || busy) return;
    const bundle = structuredClone(selected.bundle);
    if (!window.LectureRecorder.restore(bundle.source_transcript)) {
      status("请先停止录音或转录，并下载、清除当前录音，再恢复存档。"); return;
    }
    window.LectureTranslation.restore(bundle.translation); window.LectureNotes.restore(bundle.notes);
    $("session-title").value = selected.title;
    status("已恢复到工作区，可继续翻译、摘录。再次保存会建立新存档；原存档保留。"); controls();
    const record = structuredClone(selected), token = window.LectureRecorder.attachmentToken();
    void run(async (signal, current) => {
      const info = await checkAudio(record, signal, current);
      if (!current()) return;
      if (info.stored) {
        const attached = await loadAudio(record, info, token, signal, current);
        if (current()) status(attached ? "已恢复到工作区，原音频已校验并恢复回放。" : "文字已恢复；工作区或音频选择已变化，未关联迟到的音频。");
      } else status("已恢复到工作区。此存档未保存音频，可手动关联原文件。");
    });
  });
  async function checkAudio(record, signal, current) {
    const info = window.LectureSessionAudioClient.validate(await request(`/${record.session_id}/audio/info`, {}, signal), record);
    if (current() && selected?.session_id === record.session_id) {
      audioInfo = info;
      $("session-audio-info").textContent = info.stored
        ? `原音频已保存 · ${(info.source.size_bytes / 1024).toFixed(1)} KB · ${info.media_type}。恢复时会重新核对 SHA-256。`
        : "此存档未保存音频。先录制或关联原音频，再明确点击保存原音频。";
    }
    return info;
  }
  async function loadAudio(record, info, token, signal, current) {
    const blob = await window.LectureSessionAudioClient.download(config, record, info, signal);
    if (!current()) return false;
    return window.LectureRecorder.attachStoredAudio(blob, record.bundle.source_transcript.source, token, signal);
  }
  $("session-audio-refresh").addEventListener("click", () => {
    if (!selected) return;
    const record = structuredClone(selected);
    void run(async (signal, current) => { await checkAudio(record, signal, current); if (current()) status("音频附件状态已刷新。"); });
  });
  $("session-audio-save").addEventListener("click", () => {
    if (!selected) return;
    const record = structuredClone(selected), blob = window.LectureRecorder.audioFor(record.bundle.source_transcript.source);
    if (!blob) return;
    void run(async (signal, current) => {
      const body = new FormData(); body.append("file", blob, "original-audio.bin"); body.append("expected_version", String(record.version));
      status("正在上传并校验原音频，保存到本地服务…");
      const info = window.LectureSessionAudioClient.validate(await request(`/${record.session_id}/audio`, {method:"POST", body}, signal), record);
      if (!info.stored) throw new Error("音频保存状态校验失败，请检查附件状态。");
      if (current()) {
        audioInfo = info; $("session-audio-info").textContent = "原音频已保存。刷新后恢复存档即可回放；JSON 备份仍需单独保留音频文件。";
        status("原音频已校验并保存；存档正文与版本保持不变。");
      }
    });
  });
  $("session-audio-load").addEventListener("click", () => {
    if (!selected || !audioInfo?.stored) return;
    const record = structuredClone(selected), info = structuredClone(audioInfo), token = window.LectureRecorder.attachmentToken();
    void run(async (signal, current) => {
      const attached = await loadAudio(record, info, token, signal, current);
      if (current()) status(attached ? "原音频已校验并恢复回放。" : "工作区或音频选择已变化，未关联迟到的音频。");
    });
  });
  $("session-download").addEventListener("click", () => {
    if (!selected) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(selected, null, 2)], {type:"application/json"}));
    const a = document.createElement("a"); a.href = url; a.download = `lecture-session-${selected.session_id}.json`;
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("session-rename").addEventListener("click", () => {
    if (!selected) return;
    const id = selected.session_id, title = $("session-rename-title").value.trim(), version = selected.version;
    if (!title) { status("请填写存档名称。"); return; }
    void run(async (signal, current) => {
      const data = await validate(await request(`/${id}`, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({title, expected_version:version})}, signal), id, signal);
      if (current()) { show(data); status("存档已改名，正文保持原样。"); await list(signal, current); }
    });
  });
  $("session-delete").addEventListener("click", () => {
    if (!selected || !confirm(`删除“${selected.title}”及其已保存的原音频？此操作无法在应用内撤销，请先导出文字并单独下载需要保留的音频。`)) return;
    const id = selected.session_id, version = selected.version;
    void run(async (signal, current) => {
      await request(`/${id}?expected_version=${version}`, {method:"DELETE"}, signal);
      if (current()) { if (pending?.payload.session_id === id) { pending = null; savedKey = null; } selected = null; $("session-preview").hidden = true; status("存档已删除；工作区当前文字仍保留。"); offset = 0; await list(signal, current); }
    });
  });
  $("session-cancel").addEventListener("click", () => cancel("已停止等待。写入可能已完成；保存可安全重试，改名或删除请先刷新。"));
  window.addEventListener("pagehide", () => { generation++; controller?.abort(); });
  fetch("/ui/config", {cache:"no-store", signal:AbortSignal.timeout(10000)}).then(r => { if (!r.ok) throw new Error(); return r.json(); })
    .then(value => {
      if (typeof value.sessions_url !== "string" || new URL(value.sessions_url, location.href).origin !== location.origin) throw new Error();
      config = value; controls(); void run(list);
    }).catch(() => { status("存档服务配置不可用，请刷新重试。"); controls(); });
  controls();
})();

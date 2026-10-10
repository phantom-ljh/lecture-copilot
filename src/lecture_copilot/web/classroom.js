"use strict";
(() => {
  let summaryBusy = false;
  let liveBusy = false;
  const $ = id => document.getElementById(id);
  let url = null, capture = null, selected = null, busy = false, transcriptionBusy = false, notesBusy = false, searchBusy = false, translationBusy = false, generation = 0, offset = 0;
  let wholeReading = false, wholeManifest = null;
  let controller = null, audioURL = null, pendingURLs = [];
  const supported = window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode;
  const active = () => capture && capture.phase !== "done";
  const duration = samples => `${(samples / 16000).toFixed(2)} 秒`;
  function clearPending() {
    for (const object of pendingURLs) URL.revokeObjectURL(object);
    pendingURLs = []; $("classroom-pending").replaceChildren();
  }
  function clearAudio() {
    wholeManifest = null;
    $("classroom-player").pause(); $("classroom-player").removeAttribute("src"); $("classroom-player").load();
    $("classroom-audio-download").removeAttribute("href"); $("classroom-audio-output").hidden = true;
    if (audioURL) URL.revokeObjectURL(audioURL); audioURL = null;
  }
  function controls() {
    $("classroom-start").disabled = !url || !supported || !!active() || busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || window.LectureRecorder?.microphoneBusy();
    $("classroom-title").disabled = !!active();
    $("classroom-segment-seconds").disabled = !!active();
    $("classroom-stop").disabled = !active() || !["starting", "recording"].includes(capture.phase);
    $("classroom-stop").textContent = capture?.phase === "starting" ? "取消启动" : "停止并保存";
    $("classroom-retry").hidden = !active() || !capture.failed;
    $("classroom-retry").disabled = !!capture?.pumping;
    $("classroom-discard").hidden = capture?.phase !== "pending";
    for (const id of ["classroom-refresh", "classroom-open", "classroom-prev", "classroom-next"]) $(id).disabled = busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || !!active() || !url;
    $("classroom-prev").disabled ||= offset === 0;
    $("classroom-close").disabled = busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || !!active() || selected?.state !== "open";
    $("classroom-delete").disabled = busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || !!active() || !selected;
    $("classroom-manifest").disabled = busy || !selected;
    $("classroom-whole-audio").disabled = busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || !!active() || !url || !selected?.chunk_count || selected.state === "open";
    $("classroom-whole-cancel").hidden = !wholeReading;
    $("classroom-whole-manifest").disabled = busy || !wholeManifest;
    window.dispatchEvent(new CustomEvent("classroom-workspace-busy", {detail: busy || !!active()}));
  }
  function show(record) {
    selected = record; clearAudio();
    $("classroom-detail").hidden = false;
    $("classroom-summary").textContent = `${record.title} · ${{open: "未确认结束", completed: "正常停止并保存", interrupted: "录制中断"}[record.state]} · 已保存 ${duration(record.total_samples)}，${record.chunk_count} 段。`;
    $("classroom-recovery-note").textContent = record.state === "completed"
      ? "时长按实际采样计算，不能证明所有课堂声音均已采集。"
      : "这里只恢复服务端已保存的连续采样前缀。未保存尾部和页面关闭期间的声音无法恢复；不把未确认结束的录制标为完整。";
    const list = $("classroom-chunks"); list.replaceChildren();
    for (const chunk of record.chunks) {
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary";
      button.textContent = `第 ${chunk.sequence + 1} 段 · ${duration(chunk.start_sample)} 起 · ${duration(chunk.sample_count)}`;
      button.disabled = busy || !!active(); button.addEventListener("click", () => void play(chunk)); list.append(button);
    }
    window.dispatchEvent(new CustomEvent("classroom-snapshot", {detail: record}));
    controls();
  }
  window.addEventListener("classroom-decoding-bound", event => {
    if (selected?.capture_id === event.detail?.capture_id && !busy && !active() && !transcriptionBusy) show(event.detail);
  });
  function changed(value) {
    window.LectureClassroomLive?.update(value);
    const saved = value.saved;
    clearPending();
    if (value.phase === "pending") {
      for (const item of value.queue) {
        const link = document.createElement("a"); link.className = "secondary";
        const object = URL.createObjectURL(item.blob); pendingURLs.push(object);
        link.href = object; link.download = `unconfirmed-${value.id}-${item.sequence}.wav`;
        link.textContent = `下载待确认第 ${item.sequence + 1} 段`;
        $("classroom-pending").append(link);
      }
    }
    const quality = value.audioQuality;
    const inputAdvice = !quality ? "" : quality.invalid_samples > 0
      ? " 输入出现无效采样，请检查麦克风。"
      : quality.clipped_samples / quality.sample_count > 0.01
        ? " 输入可能失真，请降低麦克风增益。"
        : quality.rms < 0.005 ? " 输入很轻，请检查是否静音或靠近麦克风。" : "";
    $("classroom-status").textContent = `${{starting: "正在建立录制并请求麦克风…", recording: "正在采集并自动保存…", stopping: "正在保存最后的音频缓冲…", pending: "已停止采集，等待确认保存…", done: "录制已结束。"}[value.phase]} 已确认保存 ${duration(saved?.total_samples || 0)}，本页待确认 ${value.queue.length} 段。${value.error}${inputAdvice}`;
    if (value.phase === "done") {
      window.LectureRecorder.releaseClassroom(); show(saved); void refresh();
    }
    controls();
  }
  async function run(action, milliseconds = 15000) {
    if (busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || active()) return;
    busy = true; const current = ++generation; const owner = new AbortController(); controller = owner; controls();
    $("classroom-chunks").querySelectorAll("button").forEach(button => { button.disabled = true; });
    const timer = setTimeout(() => owner.abort(), milliseconds);
    try { await action(owner.signal, current); }
    catch (error) { if (current === generation) $("classroom-library-status").textContent = error.name === "AbortError" && wholeReading ? "整堂音频读取已取消或超时，未生成部分文件。" : error.name === "AbortError" ? "等待超时或已取消，服务端可能已完成操作，请刷新确认。" : error.message; }
    finally {
      clearTimeout(timer);
      if (current === generation) {
        busy = false; controller = null; wholeReading = false; controls();
        $("classroom-chunks").querySelectorAll("button").forEach(button => { button.disabled = !!active(); });
      }
    }
  }
  async function request(path, signal, options = {}) {
    const response = await fetch(url + path, {...options, signal, cache: "no-store", redirect: "error"});
    if (!response.ok) throw new Error(`操作失败（${response.status}），请刷新确认。`);
    return response.status === 204 ? null : response.json();
  }
  async function refresh() {
    if (!url) return;
    await run(async (signal, current) => {
      const records = await request(`?offset=${offset}&limit=20`, signal);
      if (current !== generation || signal.aborted) return;
      const select = $("classroom-saved"); select.replaceChildren();
      for (const record of records) {
        const option = document.createElement("option"); option.value = record.capture_id;
        option.textContent = `${record.title} · ${duration(record.total_samples)} · ${record.state === "open" ? "未确认结束" : record.state === "interrupted" ? "中断" : "已结束"}`;
        select.append(option);
      }
      $("classroom-library-status").textContent = `第 ${Math.floor(offset / 20) + 1} 页，共显示 ${records.length} 堂录制。`;
    });
  }
  async function play(chunk, seconds = 0) {
    await run(async (signal, current) => {
      clearAudio();
      const source = {size_bytes: chunk.size_bytes, sha256: chunk.sha256, filename: "segment.wav"};
      const blob = await window.LectureSessionAudioClient.downloadSource(
        `${url}/${selected.capture_id}/chunks/${chunk.sequence}/audio`, source, "audio/wav", signal);
      const data = await blob.arrayBuffer(), hash = await crypto.subtle.digest("SHA-256", data);
      const sha = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
      if (current !== generation || signal.aborted) return;
      if (sha !== chunk.sha256) throw new Error("音频校验失败，未提供回放。");
      audioURL = URL.createObjectURL(blob); $("classroom-player").src = audioURL;
      $("classroom-audio-download").textContent = "下载此段 WAV";
      $("classroom-audio-download").href = audioURL; $("classroom-audio-download").download = `classroom-${selected.capture_id}-${chunk.sequence}.wav`;
      $("classroom-audio-output").hidden = false;
      if (Number.isFinite(seconds) && seconds >= 0 && seconds <= chunk.sample_count / 16000) $("classroom-player").currentTime = seconds;
      $("classroom-library-status").textContent = `第 ${chunk.sequence + 1} 段已通过字节数和 SHA-256 校验，可以回放或下载。`;
    });
  }
  $("classroom-whole-audio").addEventListener("click", () => {
    if (!selected?.chunk_count || selected.state === "open") return;
    void run(async (signal, current) => {
      wholeReading = true; clearAudio(); controls();
      const snapshot = structuredClone(selected);
      const value = await window.LectureClassroomWholeAudio.assemble(url, snapshot, signal, (done, total) => {
        if (current === generation && !signal.aborted) $("classroom-library-status").textContent = `正在核验整堂音频：${done} / ${total} 段。`;
      });
      if (current !== generation || signal.aborted) return;
      wholeManifest = value.manifest; audioURL = URL.createObjectURL(value.blob);
      $("classroom-player").src = audioURL;
      $("classroom-audio-download").href = audioURL;
      $("classroom-audio-download").download = value.manifest.output.filename;
      $("classroom-audio-download").textContent = "下载整堂课 WAV";
      $("classroom-audio-output").hidden = false;
      $("classroom-library-status").textContent = `已核验 ${snapshot.chunk_count} 段，可连续回放或下载整堂课 WAV。${snapshot.state === "interrupted" ? "录制中断，仅包含已保存声音。" : "时间按已保存采样计算。"}`;
    }, 180000);
  });
  $("classroom-whole-cancel").addEventListener("click", () => {if (wholeReading) controller?.abort();});
  $("classroom-whole-manifest").addEventListener("click", () => {
    if (!wholeManifest || busy) return;
    const object = URL.createObjectURL(new Blob([JSON.stringify(wholeManifest)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = object; link.download = `classroom-${wholeManifest.capture.capture_id}-whole-source.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(object), 1000);
  });
  $("classroom-start").addEventListener("click", () => {
    if (!url || active() || busy || transcriptionBusy || searchBusy || liveBusy || summaryBusy || notesBusy || translationBusy || !supported || !window.LectureRecorder.claimClassroom()) return;
    let setup = null;
    try { setup = window.LectureClassroomLive?.setup() || null; }
    catch (error) { $("classroom-status").textContent = error.message; window.LectureRecorder.releaseClassroom(); return; }
    clearAudio(); $("classroom-detail").hidden = true; selected = null;
    window.dispatchEvent(new CustomEvent("classroom-snapshot", {detail: null}));
    const title = $("classroom-title").value.trim() || `课堂录制 ${new Date().toLocaleString()}`;
    capture = new window.LectureClassroomCapture(url, title, changed, setup, Number($("classroom-segment-seconds").value)); void capture.start(); controls();
  });
  $("classroom-stop").addEventListener("click", () => void capture?.stop(capture.phase === "starting" ? "interrupted" : "completed"));
  $("classroom-discard").addEventListener("click", () => {
    if (capture?.phase !== "pending") return;
    if (capture.queue.length && !confirm("结束等待会丢弃本页待确认片段。请先下载；服务端已保存的片段会保留。确定结束？")) return;
    capture.abandon(); capture = null; clearPending(); window.LectureRecorder.releaseClassroom();
    window.LectureClassroomLive?.abandon();
    $("classroom-status").textContent = "已结束本页等待；服务端已保存片段保留，请从列表核查。未确认尾部可能丢失。";
    controls(); void refresh();
  });
  $("classroom-retry").addEventListener("click", () => void capture?.retry());
  $("classroom-refresh").addEventListener("click", () => void refresh());
  $("classroom-prev").addEventListener("click", () => { offset = Math.max(0, offset - 20); void refresh(); });
  $("classroom-next").addEventListener("click", () => { offset += 20; void refresh(); });
  $("classroom-open").addEventListener("click", () => void run(async (signal, current) => {
    const id = $("classroom-saved").value; if (!id) return;
    const record = await request(`/${id}`, signal);
    if (current === generation && !signal.aborted) show(record);
  }));
  $("classroom-close").addEventListener("click", () => void run(async (signal, current) => {
    const record = await request(`/${selected.capture_id}/close`, signal, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({expected_chunks: selected.chunk_count, state: "interrupted"})});
    if (current === generation && !signal.aborted) { show(record); $("classroom-library-status").textContent = "已标记中断；不会补出缺失的声音。请刷新列表查看。"; }
  }));
  $("classroom-delete").addEventListener("click", () => {
    if (!selected || !confirm(`删除“${selected.title}”及全部已保存音频段？无法撤销。`)) return;
    void run(async (signal, current) => {
      await request(`/${selected.capture_id}?expected_chunks=${selected.chunk_count}`, signal, {method: "DELETE"});
      if (current === generation && !signal.aborted) { selected = null; clearAudio(); $("classroom-detail").hidden = true; window.dispatchEvent(new CustomEvent("classroom-snapshot", {detail: null})); $("classroom-library-status").textContent = "录制和音频段已删除，请刷新列表。"; }
    });
  });
  $("classroom-manifest").addEventListener("click", () => {
    if (!selected) return;
    const object = URL.createObjectURL(new Blob([JSON.stringify({schema_version: "1", capture: selected}, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = object; link.download = `classroom-${selected.capture_id}.json`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(object), 1000);
  });
  window.addEventListener("classroom-summary-state", event => { summaryBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-live-state", event => { liveBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-search-state", event => { searchBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-notes-state", event => { notesBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-translation-state", event => { translationBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-transcription-state", event => { transcriptionBusy = !!event.detail; controls(); });
  window.addEventListener("classroom-play-request", event => {
    const detail = event.detail;
    if (detail?.capture_id !== selected?.capture_id || !Number.isInteger(detail.sequence)
      || !Number.isFinite(detail.seconds) || detail.seconds < 0) return;
    const chunk = selected.chunks[detail.sequence];
    if (chunk && (!detail.audio_sha256 || detail.audio_sha256 === chunk.sha256)
      && detail.seconds <= chunk.sample_count / 16000) void play(chunk, detail.seconds);
  });
  window.addEventListener("recorder-state", controls);
  window.addEventListener("beforeunload", event => { if (active()) { event.preventDefault(); event.returnValue = ""; } });
  window.addEventListener("pagehide", () => {
    generation++; controller?.abort(); controller = null; busy = false; wholeReading = false;
    capture?.abandon(); capture = null; selected = null; transcriptionBusy = false; window.dispatchEvent(new CustomEvent("classroom-snapshot", {detail: null})); clearPending(); clearAudio();
    $("classroom-detail").hidden = true;
    $("classroom-status").textContent = "页面已离开；此前录制未确认结束，请从列表核查已保存片段。";
    window.LectureRecorder?.releaseClassroom(); controls();
  });
  window.addEventListener("pageshow", event => { if (event.persisted) void refresh(); });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error(); const config = await response.json();
      const endpoint = new URL(config.captures_url, location.href);
      if (endpoint.origin !== location.origin || endpoint.search || endpoint.hash || endpoint.username || endpoint.password) throw new Error();
      url = endpoint.pathname; await refresh();
    } catch { $("classroom-library-status").textContent = "无法检查整堂课录制服务，请刷新页面。"; }
    controls();
  })();
  controls();
})();

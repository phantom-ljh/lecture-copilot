"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_MS = 5 * 60 * 1000, MAX_BYTES = 16 * 1024 * 1024;
  let phase = "idle", generation = 0, stream = null, recorder = null;
  let chunks = [], bytes = 0, tick = null, deadline = null, stopWatchdog = null;
  let startTime = 0, endTime = 0, startedAt = null, endedAt = null, stopReason = "manual";
  let currentCourse = null, captureCourse = null, metadata = null, objectURL = null;
  let recordingBlob = null, asrConfig = null, transcribing = false, transcript = null;
  let transcriptionGeneration = 0, transcriptionController = null, live = null, liveTranslation = null;
  let attachmentGeneration = 0;
  let playbackBlob = null, classroomOwner = false;
  const supported = window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder;
  function message(text, error = false) {
    $("audio-status").textContent = text; $("audio-status").classList.toggle("error", error);
  }
  function controls() {
    $("record-clear").textContent = phase === "restored" ? "清除当前内容" : "清除录音";
    $("record-start").disabled = classroomOwner || !supported || ["requesting", "recording", "stopping", "ready", "restored"].includes(phase);
    $("record-stop").disabled = !["requesting", "recording"].includes(phase);
    $("record-stop").textContent = phase === "requesting" ? "取消等待" : "停止录音";
    $("record-clear").disabled = transcribing || ["requesting", "recording", "stopping"].includes(phase) || (!objectURL && !transcript && phase !== "restored");
    transcriptionControls();
    window.dispatchEvent(new Event("recorder-state"));
  }
  function transcriptionControls() {
    $("transcribe-button").disabled = transcribing || !recordingBlob || !asrConfig?.asr_available;
    const capturing = ["requesting", "recording", "stopping"].includes(phase);
    $("transcript-language").disabled = transcribing || capturing || phase === "restored";
    $("live-enabled").disabled = transcribing || capturing || phase === "ready" || !asrConfig?.asr_available || !window.AudioWorkletNode;
    $("live-translation-enabled").disabled = transcribing || capturing || phase === "ready"
      || !$("live-enabled").checked || !asrConfig?.translation_available;
    const hintCourse = ["ready", "restored"].includes(phase) ? captureCourse : currentCourse;
    $("asr-course-hints").disabled = transcribing || capturing || phase === "restored"
      || !hintCourse || $("transcript-language").value !== "en" || !asrConfig?.asr_available;
    if (!capturing && (!hintCourse || $("transcript-language").value !== "en")) $("asr-course-hints").checked = false;
    $("transcribe-cancel").hidden = !transcribing;
    $("record-clear").disabled = transcribing || capturing || (!objectURL && !transcript && phase !== "restored");
  }
  function invalidateTranscript() {
    transcriptionGeneration++; transcriptionController?.abort(); transcript = null;
    window.dispatchEvent(new CustomEvent("transcript-snapshot", {detail: null}));
    $("transcript-output").hidden = true; $("transcript-text").textContent = "";
  }
  function showCourse() {
    const snapshot = ["recording", "stopping", "ready", "restored"].includes(phase) ? captureCourse : currentCourse;
    $("audio-course").textContent = snapshot
      ? `${["recording", "stopping", "ready", "restored"].includes(phase) ? "本段关联" : "当前课程"}：${snapshot.course_name} · 版本 ${snapshot.course_version}`
      : "未关联课程；也可以独立录音。";
  }
  window.addEventListener("course-snapshot", (event) => {
    currentCourse = event.detail ? { ...event.detail } : null; showCourse(); transcriptionControls();
  });
  function release() {
    clearInterval(tick); clearTimeout(deadline); clearTimeout(stopWatchdog);
    stream?.getTracks().forEach((track) => { track.onended = null; track.stop(); }); stream = null;
  }
  function clearOutput() {
    attachmentGeneration++;
    playbackBlob = null;
    $("audio-attach-panel").hidden = true; $("audio-attach-file").value = "";
    $("audio-attach-status").textContent = "";
    $("audio-player").onerror = null;
    for (const id of ["audio-player", "audio-download", "audio-metadata"]) $(id).hidden = false;
    liveTranslation?.cancel(); liveTranslation = null;
    window.dispatchEvent(new CustomEvent("live-translation-state", {detail: false}));
    $("live-translation-panel").hidden = true; clearLiveTranslation(); $("live-translation-download").disabled = true;
    live?.cancel(); live = null; $("live-output").hidden = true; $("live-text").textContent = "";
    $("live-info").textContent = ""; $("live-gap-note").textContent = ""; $("live-download").disabled = true;
    $("audio-player").pause(); $("audio-player").removeAttribute("src"); $("audio-player").load();
    $("audio-download").removeAttribute("href");
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = null; metadata = null; recordingBlob = null; invalidateTranscript(); transcriptionControls(); chunks = []; bytes = 0; $("audio-output").hidden = true;
  }
  function fail(text) {
    generation++; release();
    if (recorder?.state !== "inactive") { try { recorder?.stop(); } catch { /* Already ended. */ } }
    recorder = null; clearOutput(); phase = "error"; controls(); showCourse(); message(text, true);
  }
  function stop(reason = "manual") {
    if (phase !== "recording") return;
    stopReason = reason; endTime = performance.now(); endedAt = new Date().toISOString(); phase = "stopping"; controls();
    clearInterval(tick); clearTimeout(deadline);
    message("正在完成录音文件…");
    stopWatchdog = setTimeout(() => fail("录音无法正常结束，已释放麦克风。请重新测试。"), 10000);
    try { if (recorder.state !== "inactive") recorder.stop(); }
    catch { fail("停止录音失败，已释放麦克风。请重新测试。"); }
  }
  $("record-start").addEventListener("click", async () => {
    if (classroomOwner || !supported || !["idle", "error"].includes(phase)) return;
    clearOutput(); phase = "requesting"; const current = ++generation; controls();
    message("正在请求麦克风权限，可取消等待。");
    let acquired = null;
    try {
      acquired = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      if (current !== generation) { acquired.getTracks().forEach((track) => track.stop()); return; }
      stream = acquired;
      if (!stream.getAudioTracks().some((track) => track.readyState === "live")) throw new Error("no live audio");
      const mime = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((type) => MediaRecorder.isTypeSupported(type));
      recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : {});
      recorder.ondataavailable = (event) => {
        if (current !== generation || !event.data.size) return;
        if (bytes + event.data.size > MAX_BYTES) { fail("录音超过 16 MB，已释放麦克风并丢弃本段。请录制更短片段。"); return; }
        chunks.push(event.data); bytes += event.data.size;
      };
      recorder.onerror = () => { if (current === generation) fail("录音设备或编码器发生错误，已释放麦克风。请重新测试。"); };
      recorder.onstop = () => {
        if (current !== generation) return;
        if (phase === "recording") stopReason = "device_ended";
        endedAt ||= new Date().toISOString();
        const elapsed = Math.round((endTime || performance.now()) - startTime);
        const seconds = Math.floor(elapsed / 1000);
        $("audio-clock").textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
        const mimeType = recorder.mimeType || chunks[0]?.type || "application/octet-stream";
        release();
        if (!bytes) { fail("未收到可播放的录音数据，请检查麦克风后重试。"); return; }
        const blob = new Blob(chunks, { type: mimeType }); chunks = [];
        recordingBlob = blob; objectURL = URL.createObjectURL(blob);
        const extension = mimeType.includes("webm") ? "webm" : mimeType.includes("ogg") ? "ogg" : mimeType.includes("mp4") ? "m4a" : "bin";
        const filename = `lecture-recording-${startedAt.replace(/[:.]/g, "-")}.${extension}`;
        metadata = { schema_version: "1", filename, mime_type: mimeType, size_bytes: blob.size,
          started_at: startedAt, ended_at: endedAt, elapsed_ms: elapsed,
          stop_reason: stopReason, course: captureCourse };
        $("audio-player").src = objectURL; $("audio-download").href = objectURL; $("audio-download").download = filename;
        $("audio-details").textContent = `${(blob.size / 1024).toFixed(1)} KB · ${(elapsed / 1000).toFixed(1)} 秒 · ${mimeType}`;
        $("audio-output").hidden = false; phase = "ready"; recorder = null; controls(); showCourse();
        liveTranslation?.finishPreviews();
        if (live?.active) live.finish(blob, filename);
        message(stopReason === "device_ended" ? "设备连接中断，已保留收到的录音，请回放检查。" : stopReason === "duration_limit" ? "已达到 5 分钟上限，录音可回放或下载。" : "录音完成，麦克风已释放。请回放检查后下载。");
      };
      stream.getAudioTracks().forEach((track) => { track.onended = () => stop("device_ended"); });
      startedAt = new Date().toISOString(); endedAt = null; startTime = performance.now(); endTime = 0; stopReason = "manual";
      captureCourse = currentCourse ? { ...currentCourse } : null;
      if (!captureCourse) $("asr-course-hints").checked = false;
      recorder.start(1000); phase = "recording"; controls(); showCourse();
      if ($("live-enabled").checked && asrConfig?.asr_available) {
        $("live-output").hidden = false; $("live-cancel").hidden = false;
        $("live-status").textContent = "正在启动周期字幕采集…";
        if ($("live-translation-enabled").checked && asrConfig.translation_available) {
          $("live-translation-panel").hidden = false; $("live-translation-cancel").hidden = false;
          $("live-translation-status").textContent = "等待英文字幕…";
          liveTranslation = new window.LectureLiveTranslation({timeout: asrConfig.translation_timeout_seconds,
            translate: (text, signal) => window.LectureTranslationClient.request(asrConfig, text, signal),
            onClear: clearLiveTranslation,
            onStatus: text => {
              if (current !== generation) return;
              $("live-translation-status").textContent = text;
              $("live-translation-download").disabled = !liveTranslation?.history.entries.length;
            },
            onResult: (translated, revision) => {
              if (current !== generation) return;
              if (revision.kind === "final") window.dispatchEvent(new CustomEvent("translation-snapshot", {detail: translated}));
              $("live-translation-source").textContent = translated.source_text;
              $("live-translation-text").textContent = translated.translated_text;
              $("live-translation-info").textContent = revision.kind === "final" ? "完整录音 · 中文译文"
                : `暂定窗口 · 字幕采样 ${revision.window.start_seconds.toFixed(1)}–${revision.window.end_seconds.toFixed(1)} 秒 · 中文译文`;
              $("live-translation-quality").textContent = window.LectureTranslationClient.numericWarning(translated);
              $("live-translation-output").hidden = false;
            },
            onState: state => {
              if (current !== generation) return;
              $("live-translation-cancel").hidden = !state.active || state.paused;
              window.dispatchEvent(new CustomEvent("live-translation-state", {detail: state.active && state.busy}));
            },
          });
        }
        live = new window.LectureLiveCaptions({url: asrConfig.transcribe_url, timeout: asrConfig.asr_timeout_seconds,
          language: $("transcript-language").value, course: captureCourse, useCourseHints: $("asr-course-hints").checked,
          onStatus: text => { $("live-status").textContent = text; $("live-download").disabled = !(live?.history.revisions.length || live?.history.failures.length); },
          onPreview: (result, revision) => {
            $("live-text").textContent = result.raw_text || "本次未检测到语音。";
            $("live-info").textContent = `暂定 · 字幕采样 ${revision.window.start_seconds.toFixed(1)}–${revision.window.end_seconds.toFixed(1)} 秒 · 请求等待 ${revision.service_wait_seconds.toFixed(1)} 秒 · ${result.engine} · ${result.model_name}` + recoveryNotice(result);
            if (live.history.revisions.some(item => item.gap_before)) {
              $("live-gap-note").textContent = "部分采样区间未被预览覆盖，缺口已标注在原始历史中；请核查停止后的完整转录。";
            }
            $("live-download").disabled = false; liveTranslation?.offer(revision);
          },
          onFinalFailed: () => liveTranslation?.cancel("final-asr-failed", "完整录音转录未完成，可手动生成文字后翻译。"),
          onFinal: (result, revision) => { renderTranscript(result); liveTranslation?.offer(revision); $("live-download").disabled = false; },
          onBusy: value => {
            transcribing = value; transcriptionControls();
            if (!value && phase === "ready") $("live-cancel").hidden = true;
          },
        });
        void live.begin(stream);
      }
      $("audio-clock").textContent = "00:00";
      tick = setInterval(() => {
        const seconds = Math.floor((performance.now() - startTime) / 1000);
        $("audio-clock").textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
        if (performance.now() - startTime >= MAX_MS) stop("duration_limit");
      }, 250);
      deadline = setTimeout(() => stop("duration_limit"), MAX_MS);
      message("正在录音。点击停止后可回放与下载。");
    } catch (error) {
      if (current !== generation) { acquired?.getTracks().forEach((track) => track.stop()); return; }
      const messages = { NotAllowedError: "麦克风权限被拒绝。请在浏览器站点设置中允许后重试。",
        NotFoundError: "未找到麦克风，请连接设备后重试。", NotReadableError: "无法读取麦克风，设备可能被其他程序占用。" };
      fail(messages[error.name] || "麦克风或录音格式不可用，请更换设备或浏览器后重试。");
    }
  });
  $("record-stop").addEventListener("click", () => {
    if (phase === "requesting") { generation++; phase = "idle"; controls(); message("已取消权限等待。稍后获得的麦克风会立即释放。"); }
    else stop();
  });
  $("record-clear").addEventListener("click", () => {
    if (!["ready", "restored"].includes(phase) || transcribing) return;
    clearOutput(); captureCourse = null; phase = "idle"; $("audio-clock").textContent = "00:00";
    controls(); showCourse(); message("录音已清除，可以重新录制。");
  });
  $("audio-metadata").addEventListener("click", () => {
    if (!metadata) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(metadata, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = "recording-info.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  function recoveryNotice(result) {
    const hints = result.decoding_hints;
    const notice = hints ? ` · 已使用 ${hints.phrases.length} 个已确认术语提示（课程版本 ${hints.course.course_version}），请核查识别结果。${hints.omitted_count ? `另有 ${hints.omitted_count} 个术语因限制未纳入。` : ""}` : "";
    return notice + (result.timestamp_recovery ? " · 时间戳越界后已重解码，文字可能变化；首次原始结果保留在 JSON 导出中，请对照录音核查。" : "");
  }
  function renderTranscript(result) {
    transcript = result; $("asr-hints-download").hidden = !result.decoding_hints;
    window.dispatchEvent(new CustomEvent("transcript-snapshot", {detail: result}));
    $("transcript-text").textContent = result.raw_text || "未检测到可转录的语音。";
    $("transcript-info").textContent = `${result.engine} · ${result.model_name} · ${result.language} · ${result.duration_seconds.toFixed(1)} 秒音频 · 推理 ${result.inference_seconds.toFixed(1)} 秒` + recoveryNotice(result);
    $("transcript-output").hidden = false; $("asr-status").textContent = "原始转录完成，请对照录音核查。";
  }
  window.LectureRecorder = {
    microphoneBusy() { return ["requesting", "recording", "stopping"].includes(phase); },
    claimClassroom() {
      if (classroomOwner || this.microphoneBusy()) return false;
      classroomOwner = true; controls(); return true;
    },
    releaseClassroom() { classroomOwner = false; controls(); },
    restore(result) {
    if (!["idle", "error"].includes(phase) || transcribing) return false;
    clearOutput(); phase = "restored"; captureCourse = result.course;
    $("transcript-language").value = ["en", "zh"].includes(result.language) ? result.language : "auto";
    renderTranscript(structuredClone(result));
    $("audio-output").hidden = false;
    for (const id of ["audio-player", "audio-download", "audio-metadata"]) $(id).hidden = true;
    $("audio-details").textContent = "已恢复存档文字。JSON 存档不包含音频；可读取独立附件，或选择原文件校验后回放。";
    $("audio-attach-panel").hidden = false;
    $("asr-status").textContent = "已恢复完整转录，可继续翻译和生成摘录。";
    message("已打开课堂存档。清除当前内容后可重新录音。");
    controls(); showCourse(); return true;
  }, audioFor(source) {
    return sameAudio(source) ? recordingBlob || playbackBlob : null;
  }, canAttachStoredAudio(source) {
    return phase === "restored" && sameAudio(source);
  }, attachmentToken() { return attachmentGeneration;
  }, async attachStoredAudio(file, source, token, signal) {
    if (signal?.aborted || token !== attachmentGeneration || phase !== "restored" || !sameAudio(source)) return false;
    return attachAudio(file, ++attachmentGeneration, true, signal);
  }};
  function sameAudio(source) {
    return !!source && !!transcript && source.sha256 === transcript.source.sha256
      && source.size_bytes === transcript.source.size_bytes;
  }
  $("audio-attach-file").addEventListener("change", async () => {
    const current = ++attachmentGeneration;
    const file = $("audio-attach-file").files[0];
    $("audio-attach-file").value = "";
    if (phase !== "restored" || !transcript || !file) return;
    await attachAudio(file, current);
  });
  async function attachAudio(file, current, stored = false, signal = null) {
    const source = transcript.source;
    const active = () => current === attachmentGeneration && phase === "restored" && !signal?.aborted;
    const abandoned = () => {
      if (signal?.aborted && current === attachmentGeneration && phase === "restored") {
        $("audio-attach-status").textContent = "音频校验已取消，未关联新音频。";
      }
      return false;
    };
    const status = text => { if (active()) $("audio-attach-status").textContent = text; };
    try {
      if (!file.size || file.size > MAX_BYTES || file.size !== source.size_bytes) {
        throw new Error("文件大小与存档原音频不符，请选择原始下载文件。已有回放保持不变。");
      }
      if (!crypto.subtle) throw new Error("浏览器无法校验音频，请使用 HTTPS 或本机 localhost。");
      status("正在本地校验音频 SHA-256…");
      const buffer = await file.arrayBuffer();
      if (!active()) return abandoned();
      const digest = await crypto.subtle.digest("SHA-256", buffer);
      if (!active()) return abandoned();
      const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
      if (hash !== source.sha256) throw new Error("音频内容与存档不符，请选择未经编辑或转码的原文件。已有回放保持不变。");
      const player = $("audio-player"), previous = objectURL;
      objectURL = URL.createObjectURL(file);
      const attachedURL = objectURL;
      player.pause(); player.src = objectURL; player.hidden = false;
      player.onerror = () => {
        if (phase === "restored" && objectURL === attachedURL) {
          $("audio-attach-status").textContent = "音频身份校验通过，但浏览器无法解码或播放此格式。请下载后使用兼容的播放器。";
        }
      };
      $("audio-download").href = objectURL; $("audio-download").download = source.filename;
      $("audio-download").hidden = false;
      playbackBlob = file;
      if (previous) URL.revokeObjectURL(previous);
      $("audio-details").textContent = "已关联经 SHA-256 校验的原音频，可回放和定位摘录。";
      status(stored ? "已恢复保存的原音频，校验通过。可回放和定位摘录；原始文字保持不变。"
        : "校验通过。本次选择仅用于本页回放；需要持久保留时，可在课堂存档中明确保存原音频。");
      window.dispatchEvent(new Event("audio-availability"));
      return true;
    } catch (error) {
      if (!active()) return abandoned();
      status(error instanceof Error ? error.message : "音频读取或校验失败，请重新选择原文件。");
      if (stored && active()) throw error;
      return false;
    }
  }
  function clearLiveTranslation() {
    $("live-translation-output").hidden = true;
    for (const id of ["live-translation-source", "live-translation-text", "live-translation-info", "live-translation-quality"]) $(id).textContent = "";
  }
  $("live-enabled").addEventListener("change", () => {
    if (!$("live-enabled").checked) $("live-translation-enabled").checked = false;
    transcriptionControls();
  });
  $("live-translation-cancel").addEventListener("click", () => liveTranslation?.cancel());
  $("live-translation-download").addEventListener("click", () => {
    if (!live || !liveTranslation) return;
    const bundle = {schema_version: "1", caption_history: live.history, translation_history: liveTranslation.history};
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "bilingual-caption-history.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  function cancelLive() {
    if (!live?.active) return;
    liveTranslation?.cancel(); live.cancel(); $("live-cancel").hidden = true;
    $("live-status").textContent = "字幕等待已停止，不再自动上传。服务器可能继续处理当前请求；录音仍可回放、下载或手动转录。";
    $("asr-status").textContent = "已停止字幕自动转录，可手动生成完整文字。";
  }
  $("live-cancel").addEventListener("click", cancelLive);
  $("live-download").addEventListener("click", () => {
    if (!live) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(live.history, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "caption-history.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("transcribe-button").addEventListener("click", async () => {
    if (transcribing || !recordingBlob || !asrConfig?.asr_available) return;
    liveTranslation?.cancel(); invalidateTranscript(); const current = transcriptionGeneration;
    const owner = new AbortController(); transcriptionController = owner; transcribing = true;
    transcriptionControls(); $("asr-status").textContent = "正在上传并生成原始文字，请稍候…";
    const timer = setTimeout(() => owner.abort(), (asrConfig.asr_timeout_seconds + 60) * 1000);
    try {
      const data = new FormData(); data.append("file", recordingBlob, metadata.filename);
      data.append("language", $("transcript-language").value);
      if (metadata.course) { data.append("course_id", metadata.course.course_id); data.append("course_version", metadata.course.course_version); }
      if ($("asr-course-hints").checked) data.append("use_course_hints", "true");
      const response = await fetch(asrConfig.transcribe_url, {method: "POST", body: data, signal: owner.signal});
      if (!response.ok) throw new Error({503: "本地模型、ASR 依赖或 FFmpeg 不可用，请检查启动配置。", 504: "转录超时，请录制更短片段后重试。", 422: "音频、语言或术语提示不符合要求；请确认课程术语，或关闭术语提示后重试。", 413: "音频超过上传限制。", 409: "关联课程版本已改变。原音频仍可下载，请重新录制对应课程的片段。"}[response.status] || "转录失败，请重试。原音频仍可下载。");
      const result = await response.json();
      if (current !== transcriptionGeneration) return;
      if (owner.signal.aborted) throw new DOMException("Aborted", "AbortError");
      renderTranscript(result);
    } catch (error) {
      if (current === transcriptionGeneration) $("asr-status").textContent = owner.signal.aborted
        ? "转录等待超时。服务器操作可能继续至超时，原音频仍可下载。"
        : error instanceof TypeError ? "无法连接转录服务，请检查后重试。" : error.message;
    } finally {
      clearTimeout(timer);
      if (current === transcriptionGeneration) { transcribing = false; transcriptionControls(); }
    }
  });
  $("transcribe-cancel").addEventListener("click", () => {
    cancelLive(); invalidateTranscript(); transcribing = false; transcriptionControls();
    $("asr-status").textContent = "已取消转录等待。服务器可能继续至完成或超时，原音频仍可下载。";
  });
  $("asr-hints-download").addEventListener("click", () => {
    if (!transcript?.decoding_hints) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(transcript.decoding_hints, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "asr-decoding-hints.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("asr-course-hints").addEventListener("change", () => {
    liveTranslation?.cancel(); clearLiveTranslation(); invalidateTranscript();
    $("asr-status").textContent = "术语提示设置已改变，请重新生成原始文字。";
  });
  $("transcript-language").addEventListener("change", () => { transcriptionControls(); liveTranslation?.cancel(); clearLiveTranslation(); invalidateTranscript(); $("asr-status").textContent = "语言已更改，请重新生成原始文字。"; });
  $("transcript-download").addEventListener("click", () => {
    if (!transcript) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(transcript, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "raw-transcript.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error("config");
      const value = await response.json();
      if (new URL(value.transcribe_url, location.href).origin !== location.origin || !Number.isFinite(value.asr_timeout_seconds) || value.asr_timeout_seconds < 10) throw new Error("config");
      window.LectureTranslationClient.validateConfig(value); asrConfig = value;
      $("asr-status").textContent = value.asr_available ? "本地转录组件已配置。可手动生成文字，或在录音前开启周期字幕自动上传。" : "转录尚未配置：需安装 ASR 依赖、FFmpeg，并指定本地模型目录。";
    } catch { $("asr-status").textContent = "无法检查转录服务，请刷新页面。录音与下载仍可使用。"; }
    transcriptionControls();
  })();
  window.addEventListener("pagehide", () => {
    generation++; release(); if (recorder?.state !== "inactive") { try { recorder?.stop(); } catch { /* Navigating away. */ } }
    recorder = null; transcribing = false; clearOutput(); phase = "idle"; controls(); showCourse(); $("audio-clock").textContent = "00:00";
  });
  controls();
  if (!supported) message("浏览器不支持录音，或页面不在安全环境。请使用本机 localhost / 127.0.0.1 或 HTTPS。", true);
})();

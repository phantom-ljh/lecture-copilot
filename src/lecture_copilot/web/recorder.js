"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_MS = 5 * 60 * 1000, MAX_BYTES = 16 * 1024 * 1024;
  let phase = "idle", generation = 0, stream = null, recorder = null;
  let chunks = [], bytes = 0, tick = null, deadline = null, stopWatchdog = null;
  let startTime = 0, endTime = 0, startedAt = null, endedAt = null, stopReason = "manual";
  let currentCourse = null, captureCourse = null, metadata = null, objectURL = null;
  const supported = window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder;
  function message(text, error = false) {
    $("audio-status").textContent = text; $("audio-status").classList.toggle("error", error);
  }
  function controls() {
    $("record-start").disabled = !supported || ["requesting", "recording", "stopping", "ready"].includes(phase);
    $("record-stop").disabled = !["requesting", "recording"].includes(phase);
    $("record-stop").textContent = phase === "requesting" ? "取消等待" : "停止录音";
    $("record-clear").disabled = ["requesting", "recording", "stopping"].includes(phase) || !objectURL;
  }
  function showCourse() {
    const snapshot = ["recording", "stopping", "ready"].includes(phase) ? captureCourse : currentCourse;
    $("audio-course").textContent = snapshot
      ? `${["recording", "stopping", "ready"].includes(phase) ? "本段关联" : "当前课程"}：${snapshot.course_name} · 版本 ${snapshot.course_version}`
      : "未关联课程；也可以独立录音。";
  }
  window.addEventListener("course-snapshot", (event) => {
    currentCourse = event.detail ? { ...event.detail } : null; showCourse();
  });
  function release() {
    clearInterval(tick); clearTimeout(deadline); clearTimeout(stopWatchdog);
    stream?.getTracks().forEach((track) => { track.onended = null; track.stop(); }); stream = null;
  }
  function clearOutput() {
    $("audio-player").pause(); $("audio-player").removeAttribute("src"); $("audio-player").load();
    $("audio-download").removeAttribute("href");
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = null; metadata = null; chunks = []; bytes = 0; $("audio-output").hidden = true;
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
    if (!supported || !["idle", "error"].includes(phase)) return;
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
        objectURL = URL.createObjectURL(blob);
        const extension = mimeType.includes("webm") ? "webm" : mimeType.includes("ogg") ? "ogg" : mimeType.includes("mp4") ? "m4a" : "bin";
        const filename = `lecture-recording-${startedAt.replace(/[:.]/g, "-")}.${extension}`;
        metadata = { schema_version: "1", filename, mime_type: mimeType, size_bytes: blob.size,
          started_at: startedAt, ended_at: endedAt, elapsed_ms: elapsed,
          stop_reason: stopReason, course: captureCourse };
        $("audio-player").src = objectURL; $("audio-download").href = objectURL; $("audio-download").download = filename;
        $("audio-details").textContent = `${(blob.size / 1024).toFixed(1)} KB · ${(elapsed / 1000).toFixed(1)} 秒 · ${mimeType}`;
        $("audio-output").hidden = false; phase = "ready"; recorder = null; controls(); showCourse();
        message(stopReason === "device_ended" ? "设备连接中断，已保留收到的录音，请回放检查。" : stopReason === "duration_limit" ? "已达到 5 分钟上限，录音可回放或下载。" : "录音完成，麦克风已释放。请回放检查后下载。");
      };
      stream.getAudioTracks().forEach((track) => { track.onended = () => stop("device_ended"); });
      startedAt = new Date().toISOString(); endedAt = null; startTime = performance.now(); endTime = 0; stopReason = "manual";
      captureCourse = currentCourse ? { ...currentCourse } : null;
      recorder.start(1000); phase = "recording"; controls(); showCourse();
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
    if (phase !== "ready") return;
    clearOutput(); captureCourse = null; phase = "idle"; $("audio-clock").textContent = "00:00";
    controls(); showCourse(); message("录音已清除，可以重新录制。");
  });
  $("audio-metadata").addEventListener("click", () => {
    if (!metadata) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(metadata, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = "recording-info.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  window.addEventListener("pagehide", () => {
    generation++; release(); if (recorder?.state !== "inactive") { try { recorder?.stop(); } catch { /* Navigating away. */ } }
    recorder = null; clearOutput(); phase = "idle"; controls(); showCourse(); $("audio-clock").textContent = "00:00";
  });
  controls();
  if (!supported) message("浏览器不支持录音，或页面不在安全环境。请使用本机 localhost / 127.0.0.1 或 HTTPS。", true);
})();

"use strict";
(() => {
  const $ = id => document.getElementById(id), api = window.LectureClassroomLiveClient;
  let config = null, course = null, pipeline = null, candidate = null, recording = false, latestSha = null, translationSha = null, rawKey = null, previewSession = null;
  const blockers = new Map();
  function active() { return !!pipeline && pipeline.enabled && !pipeline.failed && (pipeline.running || (!pipeline.closed && pipeline.record.state === "open")); }
  function controls() {
    const enabled = !!config?.asr_available;
    $("classroom-live-enabled").disabled = recording || active() || !enabled;
    $("classroom-live-language").disabled = recording || active();
    $("classroom-live-hints").disabled = recording || active() || !course || $("classroom-live-language").value !== "en";
    $("classroom-live-summarize").disabled = recording || active() || !config?.summary_available;
    $("classroom-live-translate").disabled = recording || active() || !enabled || !config?.translation_available || $("classroom-live-language").value === "zh";
    $("classroom-live-overlap").disabled = recording || active() || !config?.translation_available;
    if ($("classroom-live-preview")) $("classroom-live-preview").disabled = recording || active() || !config?.preview_available
      || !$("classroom-live-enabled").checked || $("classroom-live-language").value !== "en";
    $("classroom-live-cancel").hidden = !active() && !pipeline?.running;
    $("classroom-live-retry").hidden = (!pipeline?.failed && !Object.keys(pipeline?.stageErrors ?? {}).length) || pipeline.running;
    $("classroom-live-resume").disabled = recording || active() || !!pipeline?.running || [...blockers.values()].some(Boolean) || !candidate?.live_plan || !enabled || (candidate.live_plan.translate_chinese && !config?.translation_available)
      || (candidate.live_plan.summarize_chinese !== false && !config?.summary_available);
    $("classroom-live-config").textContent = enabled ? "原文和中文按保存的音频逐段更新；更多选项可调整语言、摘要和预览。"
      : "当前可录音保存。自动识别尚不可用，请在设置中检查服务器。";
    if (!pipeline && $("classroom-live-summary")) $("classroom-live-summary").textContent = $("classroom-live-enabled").checked
      ? "已选自动识别；开始录音后处理保存的音频。" : "尚未开始。未开启自动识别时，只录音保存。";
  }
  function changed(value) {
    if (pipeline !== value) return;
    controls(); window.dispatchEvent(new CustomEvent("classroom-live-state", {detail: active()}));
    $("classroom-timing-download").disabled = false;
    const pair = value.timings.snapshot().latest_pair;
    $("classroom-timing-status").textContent = pair
      ? `最近已测双语段：第 ${pair.sequence + 1} 段 / ${pair.audio_seconds.toFixed(1)} 秒音频；识别等待 ${pair.asr_wait_seconds.toFixed(1)} 秒，翻译等待 ${pair.translation_wait_seconds.toFixed(1)} 秒。`
        + ((value.overlapTranslation ? Math.max(pair.asr_wait_seconds, pair.translation_wait_seconds) : pair.request_wait_seconds) > pair.audio_seconds
          ? " 处理等待已超过输入间隔，请关注积压趋势。" : " 请结合待处理量观察，单段结果不代表整堂课速度。")
      : "等待本页完成同一段识别与翻译后显示耗时；历史结果不计作本次测速。";
    const waits = value.captionWaits.snapshot().stages;
    for (const [stage, label] of [["asr", "原文"], ["translation", "中文"]]) {
      const latest = waits[stage].recent.at(-1);
      if (latest) $("classroom-timing-status").textContent += ` 第 ${latest.sequence + 1} 段音频确认保存后至${label}核验完成：${latest.wait_seconds.toFixed(1)} 秒（含排队）。`;
    }
    const queue = api.queueStats(value.record, value.recognized, value.translationFinished);
    if ($("classroom-live-summary")) {
      const state = value.failed ? `自动处理已暂停：${value.error}` : !value.enabled ? "自动处理已停止"
        : Object.keys(value.stageErrors ?? {}).length ? "部分处理已暂停"
        : value.closed && !value.running ? "自动处理完成" : "课堂处理中";
      const paused = Object.keys(value.stageErrors ?? {}).map(stage => stage === "translation" ? "中文翻译暂停" : "摘要暂停");
      $("classroom-live-summary").textContent = `${state} · 原文 ${value.transcripts} 段`
        + (value.record.live_plan.translate_chinese ? ` · 中文 ${value.translations} 段` : "")
        + (queue.asr_chunks ? ` · 待识别 ${queue.asr_chunks} 段` : "")
        + (queue.translation_chunks ? ` · 待翻译 ${queue.translation_chunks} 段` : "")
        + (paused.length ? ` · ${paused.join("、")}，可重试` : "");
    }
    $("classroom-live-status").textContent = `${value.record.title} · 固定语言 ${value.language} · 已保存 ${value.record.chunk_count} 段音频，已有 ${value.transcripts} 段文字`
      + (value.record.live_plan.summarize_chinese !== false ? `、${value.summaryCount} 窗摘要。` : "；自动摘要未开启。")
      + (value.record.live_plan.translate_chinese ? ` 已有 ${value.translations} 段译文，${value.translationSkipped} 段原文不适用于翻译。` : "")
      + ` 待识别 ${queue.asr_chunks} 段（${queue.asr_audio_seconds.toFixed(1)} 秒音频）。`
      + (value.record.live_plan.translate_chinese ? ` 已识别、待翻译 ${queue.translation_chunks} 段（${queue.translation_audio_seconds.toFixed(1)} 秒音频）。` : "")
      + " 待处理音频量不等于字幕延迟；未保存尾部尚未计入。"
      + (value.overlapTranslation ? " 识别与翻译可并行，每个阶段最多一个任务。" : " 识别与翻译依序处理。")
      + (api.queueTrend(value.queueObservations) === "growing" ? " 最近三次保存时积压连续增加，当前处理可能跟不上录音。" : "")
      + (value.recoveries ? ` 已自动恢复尝试 ${value.recoveries}/2 次。` : "")
      + Object.entries(value.stageErrors).map(([stage, error]) => ` ${stage === "translation" ? "翻译" : "摘要"}已暂停：${error}${value.enabled && !value.failed ? " 原文识别继续；" : " "}可重试恢复。`).join("")
      + (value.failed ? ` 自动处理已暂停：${value.error} 录音与音频保存不受模型失败影响。`
        : !value.enabled ? " 已停止自动处理；当前服务端任务可能继续保存，请刷新核查。"
        : value.closed ? ` 自动处理结束。${value.skipped ? `${value.skipped} 窗原文超限，未生成摘要。` : ""}`
        : value.running ? " 正在依序处理已确认音频…" : (value.record.live_plan.summarize_chinese !== false ? " 等待下一段已确认音频；每四段原文生成摘要。" : " 等待下一段已确认音频；自动摘要未开启。"));
    if (value.latestTranscript) {
      const receipt = value.latestTranscript, key = `${receipt.sequence}:${receipt.result_sha256}`;
      if (previewSession?.capture === value.record.capture_id)
        previewSession.client.confirm(receipt.start_sample + receipt.sample_count);
      if (key !== rawKey) {
        rawKey = key; $("classroom-live-raw").hidden = false;
        $("classroom-live-raw-info").textContent = `最新原文 · 第 ${receipt.sequence + 1} 段 · 课堂 ${(receipt.start_sample / 16000).toFixed(2)}–${((receipt.start_sample + receipt.sample_count) / 16000).toFixed(2)} 秒 · 检测语言 ${receipt.result.language}${window.LectureClassroomTranslationClient.eligibility(receipt.result) !== "empty" ? "" : " · 识别未返回可读文字，请核对录音。"}`;
        $("classroom-live-raw-text").textContent = receipt.result.raw_text;
      }
    }
    if (value.latestTranslation && `${value.latestTranslation.value.sequence}:${value.latestTranslation.value.translation_sha256}` !== translationSha) {
      translationSha = `${value.latestTranslation.value.sequence}:${value.latestTranslation.value.translation_sha256}`;
      const receipt = value.latestTranslation.value;
      $("classroom-live-bilingual").hidden = false;
      $("classroom-live-translation-info").textContent = `最新译文 · 第 ${receipt.sequence + 1} 段 · 课堂 ${(receipt.start_sample / 16000).toFixed(2)}–${((receipt.start_sample + receipt.sample_count) / 16000).toFixed(2)} 秒`;
      $("classroom-live-translation-source").textContent = receipt.result.source_text;
      $("classroom-live-translation-text").textContent = receipt.result.translated_text;
      $("classroom-live-translation-review").textContent = window.LectureClassroomTranslationClient.recoveryWarning(receipt.result)
        + (receipt.result.numeric_review.requires_review
        ? "原文与译文的数字存在差异，请对照原文和录音核查。" : "数字表面核查未发现差异；不代表译文含义准确。");
    }
    if (value.latest && value.latest.summary_sha256 !== latestSha) {
      latestSha = value.latest.summary_sha256; render(value.latest, value.record);
    }
  }
  function render(value, record) {
    $("classroom-live-output").hidden = false;
    const first = value.source.sources[0], last = value.source.sources.at(-1);
    $("classroom-live-info").textContent = `最新摘要 · 课堂 ${(first.start_sample / 16000).toFixed(2)}–${((last.start_sample + last.sample_count) / 16000).toFixed(2)} 秒 · ${value.output.model_name}`;
    const list = $("classroom-live-points"); list.replaceChildren();
    if (!value.output.draft.points.length) list.textContent = "此窗口无可总结的已保存识别文字；请核对录音。";
    for (const point of value.output.draft.points) {
      const article = document.createElement("article"), text = document.createElement("p"); text.textContent = point.text; article.append(text);
      for (const id of point.citations) {
        const source = value.source.segments.find(s => s.id === id), quote = document.createElement("blockquote");
        quote.textContent = source.text;
        const label = document.createElement("p"); label.textContent = `原句 ${id} · 课堂 ${(record.chunks[source.sequence].start_sample / 16000 + source.start_seconds).toFixed(2)} 秒`;
        article.append(label, quote);
      }
      list.append(article);
    }
  }
  function start(record) {
    pipeline?.cancel(); latestSha = null; translationSha = null; rawKey = null; $("classroom-live-raw").hidden = true; $("classroom-live-output").hidden = true; $("classroom-live-bilingual").hidden = true;
    window.dispatchEvent(new CustomEvent("classroom-live-review-snapshot", {detail: record}));
    pipeline = new api.Pipeline(config, record, changed, undefined,
      {overlapTranslation: $("classroom-live-overlap").checked}); void pipeline.pump(); changed(pipeline);
  }
  window.LectureClassroomLive = {
    setup() {
      if (!$("classroom-live-enabled").checked) return null;
      if (!config?.asr_available) throw new Error("服务器尚未配置自动识别，请在设置中检查。");
      const language = $("classroom-live-language").value, use = $("classroom-live-hints").checked;
      if (use && (language !== "en" || !course)) throw new Error("请先打开已确认术语的保存课程，或取消术语提示。");
      const translate = $("classroom-live-translate").checked;
      if (translate && (language === "zh" || !config.translation_available)) throw new Error("请配置服务端英译中模型，或取消自动翻译。");
      const summarize = $("classroom-live-summarize").checked;
      const preview = $("classroom-live-preview")?.checked === true;
      if (preview && (!config.preview_available || language !== "en")) throw new Error("服务器尚未启用英文临时字幕。");
      if (summarize && !config.summary_available) throw new Error("请配置服务端摘要模型，或取消自动摘要。");
      const plan = {language, summarize_chinese: summarize, translate_chinese: translate, use_course_hints: use, ...(use ? {course_id: course.course_id, course_version: course.course_version, hint_items: window.LectureCourseHintPicker.selection(course)} : {})};
      return async owner => {
        const prepared = await owner.json(`/${owner.id}/live-plan`, plan);
        if (!prepared.live_plan || prepared.live_plan.language !== language || prepared.live_plan.summarize_chinese !== summarize || prepared.live_plan.translate_chinese !== translate || !!prepared.decoding_hints !== use) throw new Error("自动处理配置回执不一致。");
        if (preview && !owner.cancelled && !owner.abandoned) {
          let shown = null;
          owner.preview = new window.LectureClassroomPreviewClient(config.preview_url, translate, state => {
            const panel = $("classroom-preview"); panel.hidden = ["stopped", "confirmed"].includes(state.status);
            if (state.value) shown = state.value;
            if (panel.hidden) shown = null;
            $("classroom-preview-info").textContent = shown
              ? `临时预览 · ${(shown.start_sample/16000).toFixed(1)}–${((shown.start_sample+shown.sample_count)/16000).toFixed(1)} 秒 · 可能改写，以保存字幕为准${use ? "；本预览未使用课程术语" : ""}${shown.agreement ? `；${shown.agreement.matched_word_count} 个词在两次识别中一致，仍可能有误` : ""}${state.status === "translating" ? "；中文翻译中" : state.status === "pending" ? "；更新中" : state.status === "partial" ? "；中文暂缓，先显示英文" : state.status === "unavailable" ? "；预览暂缓" : ""}`
              : state.status === "pending" ? "临时预览处理中，正式字幕继续保存…" : "临时预览暂缓，正式字幕继续保存。";
            if (state.value || panel.hidden) {
              $("classroom-preview-prefix").textContent = state.value?.agreement?.consistent_prefix ?? "";
              $("classroom-preview-pending").textContent = state.value?.agreement?.pending_text
                ?? state.value?.transcription.raw_text ?? "";
              $("classroom-preview-translation").textContent = state.value?.translation?.translated_text
                ?? (state.status === "translating" ? "中文翻译中…" : state.value?.translation_status === "failed" ? "临时翻译暂不可用。" : "");
            }
          }, config.preview_delta_available === true, true, config.preview_busy_recovery_available === true);
          previewSession = {capture:prepared.capture_id, client:owner.preview};
        }
        if (!owner.cancelled && !owner.abandoned) start(prepared);
        return prepared;
      };
    },
    update(owner) {
      recording = owner.phase !== "done";
      if (owner.saved) window.dispatchEvent(new CustomEvent("classroom-live-review-snapshot", {detail: owner.saved}));
      if (pipeline && owner.saved?.capture_id === pipeline.record.capture_id) {
        try { pipeline.update(owner.saved); }
        catch (error) { pipeline.cancel(); pipeline.failed = true; pipeline.error = error.message; changed(pipeline); }
      }
      controls();
    },
    abandon() { pipeline?.cancel(); recording = false; controls(); },
  };
  window.addEventListener("course-snapshot", event => { course = event.detail ? structuredClone(event.detail) : null; controls(); });
  window.addEventListener("classroom-snapshot", event => { candidate = event.detail ? structuredClone(event.detail) : null; controls(); });
  for (const name of ["classroom-workspace-busy", "classroom-transcription-state", "classroom-summary-state", "classroom-notes-state", "classroom-translation-state", "classroom-search-state"]) {
    window.addEventListener(name, event => { blockers.set(name, !!event.detail); controls(); });
  }
  $("classroom-timing-download").addEventListener("click", () => {
    if (!pipeline) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(pipeline.report(), null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "classroom-timing-report.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("classroom-live-enabled").addEventListener("change", () => {
    if (!$("classroom-live-enabled").checked) {
      $("classroom-live-translate").checked = false;
      $("classroom-live-summarize").checked = false;
      if ($("classroom-live-preview")) $("classroom-live-preview").checked = false;
    }
    controls();
  });
  $("classroom-live-translate").addEventListener("change", () => {
    if ($("classroom-live-translate").checked && !$("classroom-live-enabled").disabled)
      $("classroom-live-enabled").checked = true;
    controls();
  });
  $("classroom-live-language").addEventListener("change", () => { if ($("classroom-live-language").value !== "en") { $("classroom-live-hints").checked = false; if ($("classroom-live-preview")) $("classroom-live-preview").checked = false; } if ($("classroom-live-language").value === "zh") $("classroom-live-translate").checked = false; controls(); });
  $("classroom-live-cancel").addEventListener("click", () => pipeline?.cancel());
  $("classroom-live-retry").addEventListener("click", () => void pipeline?.retry());
  $("classroom-live-resume").addEventListener("click", () => { if (!$("classroom-live-resume").disabled) start(candidate); });
  window.addEventListener("pagehide", () => { pipeline?.cancel(); pipeline = null; recording = false; candidate = null; latestSha = null; translationSha = null; rawKey = null; controls(); });
  (async () => {
    try {
      const response = await fetch("/ui/config", {cache: "no-store", signal: AbortSignal.timeout(10000)}); if (!response.ok) throw new Error();
      const value = await response.json();
      if (typeof value.captures_url !== "string" || new URL(value.captures_url, location.href).origin !== location.origin
        || !Number.isFinite(value.asr_timeout_seconds) || value.asr_timeout_seconds < 10 || value.asr_timeout_seconds > 600
        || !Number.isFinite(value.translation_timeout_seconds) || value.translation_timeout_seconds < 10 || value.translation_timeout_seconds > 300
        || !Number.isFinite(value.summary_timeout_seconds) || value.summary_timeout_seconds < 10 || value.summary_timeout_seconds > 300) throw new Error();
      config = value; $("classroom-live-summarize").checked = false;
    } catch { $("classroom-live-status").textContent = "无法读取自动处理配置，请刷新。"; }
    controls();
  })();
})();

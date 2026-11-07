"use strict";
(() => {
  function validateConfig(config) {
    if (new URL(config.translate_url, location.href).origin !== location.origin
        || !Number.isFinite(config.translation_timeout_seconds)
        || config.translation_timeout_seconds < 10 || config.translation_timeout_seconds > 180) {
      throw new Error("翻译服务配置无效。");
    }
    return config;
  }
  async function request(config, text, signal) {
    validateConfig(config);
    const checkAbort = () => { if (signal.aborted) throw new DOMException("Aborted", "AbortError"); };
    checkAbort();
    const response = await fetch(config.translate_url, {
      method: "POST", headers: {"Content-Type": "application/json"}, signal,
      body: JSON.stringify({text, source_language: "en", target_language: "zh-Hans"})
    });
    checkAbort();
    if (!response.ok) throw new Error({429: "翻译服务繁忙，原文保留，请稍后重试。", 503: "本地翻译服务不可用。", 504: "翻译服务超时。"}[response.status]
      || "翻译服务失败。");
    return validate(await response.json(), text, signal);
  }
  async function validate(data, text, signal = new AbortController().signal) {
    const checkAbort = () => { if (signal.aborted) throw new DOMException("Aborted", "AbortError"); };
    checkAbort();
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    checkAbort();
    const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    if (data.source_text !== text || data.source_sha256 !== hash
        || data.source_language !== "en" || data.target_language !== "zh-Hans"
        || typeof data.translated_text !== "string" || !data.translated_text.trim()
        || !Array.isArray(data.chunks) || !data.chunks.length || data.chunks.length > 64
        || data.chunks.some(c => typeof c?.source_text !== "string" || !c.source_text
          || typeof c?.translated_text !== "string" || (c.source_text.trim() && !c.translated_text.trim())
          || (c.decode_recovery != null && c.decode_recovery !== "punctuation_split_after_decode_limit"))
        || data.chunks.map(c => c.source_text).join("") !== text
        || data.chunks.filter(c => c.translated_text).map(c => c.translated_text).join("\n") !== data.translated_text) {
      throw new Error("译文与原文校验失败，请重试。");
    }
    return data;
  }
  function numericWarning(data) {
    const recovery = data.chunks?.some(c => c.decode_recovery === "punctuation_split_after_decode_limit")
      ? "译文已分句恢复，请核对术语和句意。" : "";
    const review = data.numeric_review;
    if (!review) return recovery + "数字检查未执行。请对照原文核查金额、数量和单位。";
    if (!review.requires_review) return recovery + "数字写法检查未发现差异，仍需核查语义、金额和单位。";
    const missing = review.unmatched_source_numbers.join("、"), extra = review.unexpected_target_numbers.join("、");
    return recovery + `请核查数字：${missing ? `原文未直接匹配 ${missing}。` : ""}${extra ? `译文额外出现 ${extra}。` : ""}中文数字或单位换算也可能产生提示；译文未经自动修正。`;
  }
  window.LectureTranslationClient = {request, validate, validateConfig, numericWarning};
})();

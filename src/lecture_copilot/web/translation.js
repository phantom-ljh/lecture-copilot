(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  let config = null, source = null, result = null, controller = null, generation = 0, busy = false;
  function controls() {
    $("translate-button").disabled = busy || !config?.translation_available || !source
      || source.language !== "en" || !source.raw_text?.trim() || source.raw_text.length > 6000;
    $("translate-cancel").hidden = !busy;
  }
  function reset(snapshot) {
    generation++; controller?.abort(); controller = null; busy = false;
    source = snapshot ? structuredClone(snapshot) : null; result = null;
    $("translation-output").hidden = true; $("translation-text").textContent = "";
    $("translation-info").textContent = "";
    $("translation-status").textContent = !config ? "正在检查本地翻译服务…"
      : !config.translation_available ? "本地翻译服务未配置。"
      : source?.language !== "en" ? "目前支持完整英文转录转为简体中文。"
      : source.raw_text.length > 6000 ? "原文超过 6000 字符，本轮暂不支持。"
      : !source.raw_text.trim() ? "原文没有可翻译内容。" : "可点击生成中文译文。";
    controls();
  }
  window.addEventListener("transcript-snapshot", event => reset(event.detail));
  window.addEventListener("pagehide", () => reset(null));
  $("translate-button").addEventListener("click", async () => {
    if ($("translate-button").disabled) return;
    const snapshot = structuredClone(source), current = ++generation, owner = new AbortController();
    controller = owner; busy = true; result = null; controls();
    $("translation-output").hidden = true;
    $("translation-status").textContent = "正在本地翻译，请稍候…";
    const timer = setTimeout(() => owner.abort(), (config.translation_timeout_seconds + 10) * 1000);
    try {
      const response = await fetch(config.translate_url, {
        method: "POST", headers: {"Content-Type": "application/json"}, signal: owner.signal,
        body: JSON.stringify({text: snapshot.raw_text, source_language: "en", target_language: "zh-Hans"})
      });
      const data = await response.json();
      if (current !== generation) return;
      if (!response.ok) throw new Error("翻译服务失败，请重试或检查本地模型。");
      const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(snapshot.raw_text));
      if (current !== generation) return;
      const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
      if (data.source_text !== snapshot.raw_text || data.source_sha256 !== hash
          || data.source_language !== "en" || data.target_language !== "zh-Hans"
          || typeof data.translated_text !== "string" || !data.translated_text.trim()
          || !Array.isArray(data.chunks) || data.chunks.map(c => c.source_text).join("") !== snapshot.raw_text
          || data.chunks.filter(c => c.translated_text).map(c => c.translated_text).join("\n") !== data.translated_text) {
        throw new Error("译文与原文校验失败，请重试。");
      }
      result = data;
      $("translation-text").textContent = data.translated_text;
      $("translation-info").textContent = `${data.engine} · ${data.model_name} · 简体中文`;
      $("translation-output").hidden = false;
      $("translation-status").textContent = "中文翻译完成，请对照原始转录核查。";
    } catch (error) {
      if (current === generation) $("translation-status").textContent = owner.signal.aborted
        ? "翻译等待已超时，可重试；原文保留。" : (error.message || "翻译失败，请重试。");
    } finally {
      clearTimeout(timer);
      if (current === generation) { busy = false; controller = null; controls(); }
    }
  });
  $("translate-cancel").addEventListener("click", () => {
    generation++; controller?.abort(); controller = null; busy = false; controls();
    $("translation-status").textContent = "已取消翻译等待，原始转录保留。";
  });
  $("translation-download").addEventListener("click", () => {
    if (!source || !result) return;
    const bundle = {schema_version: "1", source_transcript: source, translation: result};
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = "translated-transcript.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  fetch("/ui/config", {cache: "no-store"}).then(response => {
    if (!response.ok) throw new Error("configuration unavailable");
    return response.json();
  }).then(value => { config = value; reset(source); }).catch(() => {
    $("translation-status").textContent = "无法检查翻译服务，请刷新重试。"; controls();
  });
})();

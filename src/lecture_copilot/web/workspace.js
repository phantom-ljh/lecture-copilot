"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const labels = {
    topics: "章节", glossary: "术语", acronyms: "缩写", formulas: "公式",
    asr_phrase_hints: "识别短语", sources: "来源文件",
  };
  const warningLabels = {
    rule_based_candidates_require_review: "术语与缩写为候选结果，需要确认",
    no_readable_text: "未提取到可用文字，请尝试带文字层的课件",
    no_explicit_topics: "未检测到明确章节标题",
    conflicting_glossary_definitions: "同一术语存在不同定义，请对照原文",
    conflicting_acronym_expansions: "同一缩写存在不同展开形式",
    long_heading_skipped: "部分过长标题未纳入章节地图",
    long_line_skipped: "部分过长段落未用于术语提取",
    phrase_hints_truncated: "识别短语较多，当前保留部分结果",
    pdf_native_text_only: "PDF 使用已有文字层，未启用 OCR 或复杂版式识别",
    no_text_extracted: "未提取到文字，扫描件可能需要 OCR",
  };
  const errorLabels = {
    invalid_file: "文件格式、大小或结构不符合要求。",
    parser_failed: "无法完整读取该文件，可能已损坏、加密或超过页数限制。",
    dependency_unavailable: "解析组件未安装，请按项目启动说明安装依赖。",
    parse_timeout: "解析超时，可减少文件页数后重试。",
    result_too_large: "提取结果过大，请拆分文件后重试。",
  };
  let config = null, selected = [], pack = null, busy = false, active = "topics";
  let generation = 0, controller = null;
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function status(text, error = false) {
    $("status").textContent = text;
    $("status").classList.toggle("error", error);
    $("status").hidden = !text;
  }
  function flow(stage) {
    ["step-upload", "step-parse", "step-context"].forEach((id, index) => {
      $(id).classList.toggle("current", index === stage);
      $(id).classList.toggle("done", index < stage);
    });
  }
  function setBusy(value) {
    busy = value;
    for (const id of ["course-name", "files", "browse-files", "reset-button"]) $(id).disabled = value;
    $("build-button").disabled = value || !config;
    $("build-button").textContent = value ? "正在处理课件…" : "生成课程上下文 →";
    $("cancel-button").hidden = !value;
    $("course-form").setAttribute("aria-busy", String(value));
    document.querySelectorAll(".remove-file").forEach((button) => { button.disabled = value; });
  }
  function invalidate() {
    pack = null;
    $("results").hidden = true;
    $("rejections").hidden = true;
    $("export-button").disabled = true;
    $("result-list").replaceChildren();
    $("search").value = "";
    status(""); flow(0);
  }
  function fileList() {
    $("file-list").replaceChildren();
    selected.forEach((file, index) => {
      const row = node("li");
      row.append(node("span", file.name, "file-name"), node("span", `${(file.size / 1048576).toFixed(2)} MB`, "file-size"));
      const remove = node("button", "×", "remove-file");
      remove.type = "button";
      remove.setAttribute("aria-label", `移除 ${file.name}`);
      remove.addEventListener("click", () => { selected.splice(index, 1); invalidate(); fileList(); });
      row.append(remove); $("file-list").append(row);
    });
  }
  function choose(files) {
    if (busy) return;
    selected = Array.from(files);
    invalidate(); fileList();
  }
  async function request(url, options, timeout) {
    const owner = controller;
    const timer = setTimeout(() => owner.abort("timeout"), timeout);
    try {
      const response = await fetch(url, { ...options, signal: owner.signal });
      if (!response.ok) {
        if (response.status === 422) throw new Error("请求未通过检查。请减少课件或检查课程名称后重试。");
        if (response.status === 413) throw new Error("上传内容超过服务限制，请减少文件后重试。");
        throw new Error("服务暂时无法完成请求，请稍后重试。");
      }
      try { return await response.json(); }
      catch { throw new Error("服务返回了无法读取的结果，请重试。"); }
    } finally { clearTimeout(timer); }
  }
  function showRejections(items) {
    $("rejection-list").replaceChildren();
    items.forEach((item) => $("rejection-list").append(node("li",
      `${item.filename || "未命名文件"}：${errorLabels[item.code] || "文件处理失败，请重试。"}`)));
    $("rejections").hidden = items.length === 0;
  }
  function formatLocation(ref, source) {
    const parts = [ref.locator, ...(ref.additional_locators || [])].map((place) => {
      if (place.slide_number) return `第 ${place.slide_number} 张幻灯片`;
      if (place.sheet_name) return `工作表 ${place.sheet_name}${place.cell_range ? ` · ${place.cell_range}` : ""}`;
      if (place.page_number) return source?.source.source_format === "xlsx"
        ? `第 ${place.page_number} 个工作表` : `第 ${place.page_number} 页`;
      return "位置未提供";
    });
    return [...new Set(parts)].join(" / ");
  }
  function evidence(card, entries) {
    entries.forEach((ref) => {
      const source = pack.sources.find((entry) => entry.source.id === ref.source_document_id);
      const detail = node("details");
      detail.append(node("summary", `${source?.source.filename || "来源文件"} · ${formatLocation(ref, source)} · 查看原文`));
      detail.append(node("blockquote", ref.quote)); card.append(detail);
    });
  }
  function render() {
    if (!pack) return;
    const query = $("search").value.trim().toLocaleLowerCase();
    const items = pack[active].filter((item) => {
      const text = typeof item === "string" ? item : [item.name, item.term, item.definition,
        item.acronym, item.expansion, item.text, item.source?.filename,
        ...(item.evidence || []).map((ref) => ref.quote)].filter(Boolean).join(" ");
      return text.toLocaleLowerCase().includes(query);
    });
    $("result-list").replaceChildren();
    if (!items.length) {
      const empty = query ? "没有匹配的结果。可以换一个关键词试试。" : {
        topics: "没有明确的章节标题。基础 PDF 解析可能仅保留文字。",
        glossary: "未发现符合明确定义格式的术语。",
        acronyms: "未发现可验证首字母的缩写与展开形式。",
        formulas: "没有明确标注的公式。普通文字中的等式尚未自动分类。",
        asr_phrase_hints: "当前没有可用的识别短语。", sources: "当前没有来源文件。",
      }[active];
      $("result-list").append(node("p", empty, "empty-result")); return;
    }
    if (active === "asr_phrase_hints") {
      $("result-list").append(node("p", "这些短语供后续语音识别模块使用。"));
      const list = node("div", undefined, "hint-list");
      items.forEach((item) => list.append(node("span", item, "hint")));
      $("result-list").append(list); return;
    }
    items.forEach((item) => {
      const card = node("article", undefined, "result-card");
      const heading = node("div", undefined, "card-heading");
      heading.append(node("h3", item.name || item.term || item.acronym || item.text || item.source?.filename));
      if (item.review_required) heading.append(node("span", "待确认", "candidate"));
      card.append(heading);
      if (active === "topics") card.append(node("p", item.section_path.join(" / ")));
      if (active === "glossary") card.append(node("p", item.definition));
      if (active === "acronyms") card.append(node("p", item.expansion));
      if (active === "sources") {
        card.append(node("p", `${item.source.source_format.toUpperCase()} · ${(item.source.size_bytes / 1048576).toFixed(2)} MB`));
        item.warnings.forEach((code) => card.append(node("p", warningLabels[code] || "课件包含处理提示，请对照原文。")));
      } else evidence(card, item.evidence);
      $("result-list").append(card);
    });
  }
  function showPack(value) {
    pack = value;
    $("results-title").textContent = pack.course_name;
    $("result-summary").textContent = `${pack.sources.length} 个来源文件 · ${pack.topics.length} 个章节 · ${pack.glossary.length} 条术语 · ${pack.acronyms.length} 个缩写`;
    $("warnings").replaceChildren();
    pack.warnings.forEach((code) => $("warnings").append(node("span", warningLabels[code] || "结果包含处理提示，请对照原文。", "warning-badge")));
    pack.sources.forEach((source) => source.warnings.forEach((code) => $("warnings").append(node("span",
      `${source.source.filename}：${warningLabels[code] || "课件包含处理提示"}`, "warning-badge"))));
    active = Object.keys(labels).find((key) => pack[key].length > 0) || "topics";
    $("view-tabs").replaceChildren();
    Object.entries(labels).forEach(([key, label]) => {
      const button = node("button", `${label} ${pack[key].length}`);
      button.type = "button"; button.dataset.view = key;
      button.setAttribute("aria-pressed", String(key === active));
      button.addEventListener("click", () => {
        active = key;
        $("view-tabs").querySelectorAll("button").forEach((tab) => tab.setAttribute("aria-pressed", String(tab === button)));
        render();
      });
      $("view-tabs").append(button);
    });
    $("results").hidden = false; $("export-button").disabled = false; render();
  }
  $("browse-files").addEventListener("click", () => $("files").click());
  $("files").addEventListener("change", (event) => { choose(event.target.files); event.target.value = ""; });
  $("course-name").addEventListener("input", invalidate);
  $("search").addEventListener("input", render);
  $("reset-button").addEventListener("click", () => {
    selected = []; $("course-name").value = ""; $("files").value = "";
    invalidate(); fileList(); $("course-name").focus();
  });
  ["dragenter", "dragover"].forEach((type) => $("drop-zone").addEventListener(type, (event) => {
    event.preventDefault(); if (!busy) $("drop-zone").classList.add("dragging");
  }));
  ["dragleave", "drop"].forEach((type) => $("drop-zone").addEventListener(type, (event) => {
    event.preventDefault(); $("drop-zone").classList.remove("dragging");
    if (type === "drop") choose(event.dataTransfer.files);
  }));
  $("cancel-button").addEventListener("click", () => {
    generation++; controller?.abort("cancelled"); setBusy(false); flow(0);
    status("已取消等待。服务器上的解析可能仍会执行至完成或超时。");
  });
  $("export-button").addEventListener("click", () => {
    if (!pack || busy) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(pack, null, 2)], { type: "application/json;charset=utf-8" }));
    const link = node("a"); link.href = url; link.download = "course-context.json";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("course-form").addEventListener("submit", async (event) => {
    event.preventDefault(); if (busy || !config) return;
    const name = $("course-name").value.trim();
    if (!name) { status("请填写课程名称。", true); $("course-name").focus(); return; }
    if (!selected.length) { status("请至少选择一个课程文件。", true); return; }
    if (selected.length > config.max_files) { status(`每次最多选择 ${config.max_files} 个文件。`, true); return; }
    const invalid = selected.find((file) => !/\.(pdf|pptx|docx|xlsx)$/i.test(file.name) || !file.size || file.size > config.max_file_bytes);
    if (invalid) { status(`${invalid.name}：文件为空、格式不支持或超过大小限制。`, true); return; }
    invalidate(); const current = ++generation; controller = new AbortController(); setBusy(true);
    try {
      flow(1); status("正在验证并读取课件，请稍候…");
      const data = new FormData(); selected.forEach((file) => data.append("files", file));
      const parsed = await request(config.parse_url, { method: "POST", body: data },
        (selected.length * (config.parse_timeout_seconds + 20) + 20) * 1000);
      if (current !== generation) return;
      showRejections(parsed.rejected);
      if (!parsed.parsed.length) { status("没有可生成上下文的文件，请查看文件处理提示。", true); flow(0); return; }
      flow(2); status("课件已读取，正在整理章节与术语…");
      const result = await request(config.context_url, { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ course: { name }, documents: parsed.parsed }),
      }, 60000);
      if (current !== generation) return;
      showPack(result); flow(3);
      status(`已完成基础提取。${parsed.rejected.length ? "部分文件未能处理，请查看提示。" : "请对照原文检查候选结果。"}`);
    } catch (error) {
      if (current !== generation) return;
      status(error.name === "AbortError" || controller.signal.aborted
        ? "请求等待超时，请减少文件或稍后重试。"
        : error instanceof TypeError ? "服务连接或结果读取失败，请检查服务后重试。" : error.message, true); flow(0);
    } finally { if (current === generation) setBusy(false); }
  });
  (async () => {
    const setup = new AbortController();
    const timer = setTimeout(() => setup.abort(), 10000);
    try {
      const response = await fetch("/ui/config", { cache: "no-store", signal: setup.signal });
      if (!response.ok) throw new Error("config");
      config = await response.json();
      if (![config.max_files, config.max_file_bytes, config.parse_timeout_seconds].every((value) => Number.isFinite(value) && value > 0)
          || [config.parse_url, config.context_url].some((url) => new URL(url, location.href).origin !== location.origin)) throw new Error("config");
      $("upload-limit").textContent = `每次最多 ${config.max_files} 个文件 · 每个文件不超过 ${config.max_file_bytes / 1048576} MB`;
      setBusy(false);
    } catch { config = null; status("无法读取服务配置，请刷新页面或检查后端是否启动。", true); }
    finally { clearTimeout(timer); }
  })();
})();

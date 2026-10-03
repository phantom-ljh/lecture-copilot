"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const PAGE_SIZE = 50;
  let segments = [], matches = [], page = 0, generation = 0, seekGeneration = 0;

  function seek(segment, current) {
    if (current !== generation) return;
    const player = $("audio-player"), url = player.getAttribute("src");
    const attempt = ++seekGeneration;
    const active = () => current === generation && attempt === seekGeneration
      && url === player.getAttribute("src");
    if (!url || player.readyState < 1 || player.error || Number.isNaN(player.duration)) {
      $("transcript-seek-status").textContent = "音频尚未就绪，无法定位回放。恢复的存档请先关联原音频。";
      return;
    }
    try {
      const target = Math.min(segment.start_seconds, player.duration);
      player.currentTime = target;
      $("transcript-seek-status").textContent = `已定位到 ${target.toFixed(1)} 秒 · 原始片段 ${segment.index + 1}。`;
      player.play().catch(() => {
        if (active()) $("transcript-seek-status").textContent = "已定位，请使用播放器开始回放。";
      });
    } catch {
      if (active()) $("transcript-seek-status").textContent = "音频暂时无法定位，请使用播放器重试。";
    }
  }

  function render() {
    const offset = page * PAGE_SIZE, current = generation;
    const fragment = document.createDocumentFragment();
    for (const segment of matches.slice(offset, offset + PAGE_SIZE)) {
      const row = document.createElement("article"); row.className = "transcript-segment";
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary";
      button.textContent = `${segment.start_seconds.toFixed(1)}–${segment.end_seconds.toFixed(1)} 秒 · 片段 ${segment.index + 1}`;
      button.setAttribute("aria-label", `定位回放原始片段 ${segment.index + 1}，${segment.start_seconds.toFixed(1)} 秒`);
      button.addEventListener("click", () => seek(segment, current));
      const quote = document.createElement("p"); quote.textContent = segment.text;
      row.append(button, quote); fragment.append(row);
    }
    $("transcript-segments").replaceChildren(fragment);
    $("transcript-search-info").textContent = !segments.length ? "没有可浏览的转录片段。"
      : !matches.length ? `没有匹配片段 · 共 ${segments.length} 个原始片段。`
        : `匹配 ${matches.length} / ${segments.length} 个片段 · 显示 ${offset + 1}–${Math.min(offset + PAGE_SIZE, matches.length)} · 第 ${page + 1} / ${Math.ceil(matches.length / PAGE_SIZE)} 页`;
    $("transcript-prev").disabled = page === 0;
    $("transcript-next").disabled = offset + PAGE_SIZE >= matches.length;
    $("transcript-search-clear").disabled = !$("transcript-search").value;
  }

  function filter() {
    const query = $("transcript-search").value.trim().toLowerCase();
    matches = query ? segments.filter(segment => segment.searchText.includes(query)) : segments;
    page = 0; render();
  }
  $("transcript-search").addEventListener("input", filter);
  $("transcript-search-clear").addEventListener("click", () => {
    $("transcript-search").value = ""; filter(); $("transcript-search").focus();
  });
  $("transcript-prev").addEventListener("click", () => { if (page > 0) { page--; render(); } });
  $("transcript-next").addEventListener("click", () => {
    if ((page + 1) * PAGE_SIZE < matches.length) { page++; render(); }
  });
  window.addEventListener("transcript-snapshot", event => {
    generation++; seekGeneration++;
    segments = (event.detail?.segments || []).map((segment, index) => ({
      text: segment.text, start_seconds: segment.start_seconds, end_seconds: segment.end_seconds,
      index, searchText: segment.text.toLowerCase()
    }));
    $("transcript-search").value = ""; $("transcript-search").disabled = !segments.length;
    $("transcript-seek-status").textContent = "";
    filter();
  });
  render();
})();

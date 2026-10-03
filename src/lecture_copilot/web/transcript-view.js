"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const PAGE_SIZE = 50;
  let segments = [], matches = [], page = 0, generation = 0, seekGeneration = 0;
  let lookup = () => -1, positions = new Map(), rows = new Map();
  let highlighted = null;

  function updatePlayback() {
    const player = $("audio-player");
    const ready = !!player.getAttribute("src") && player.readyState >= 1 && !player.error && segments.length > 0;
    $("transcript-follow").disabled = !ready;
    if (!ready) $("transcript-follow").checked = false;
    const index = ready ? lookup(player.currentTime) : -1;
    const position = positions.get(index);
    if ($("transcript-follow").checked && position !== undefined) {
      const targetPage = Math.floor(position / PAGE_SIZE);
      if (page !== targetPage) {
        if ($("transcript-segments").contains(document.activeElement)) $("transcript-follow").checked = false;
        else { page = targetPage; render(); return; }
      }
    }
    const row = rows.get(index) || null;
    if (highlighted !== row) {
      if (highlighted) {
        highlighted.classList.remove("is-current");
        highlighted.querySelector("button").removeAttribute("aria-current");
      }
      if (row) {
        row.classList.add("is-current"); row.querySelector("button").setAttribute("aria-current", "time");
      }
      highlighted = row;
    }
    const message = !ready ? "关联可播放音频后，可显示当前时间对应的原始片段。"
      : index < 0 ? "当前时间没有对应的转录片段；不代表录音没有声音。"
        : `当前时间对应原始片段 ${index + 1} · ASR 时间戳` + (position === undefined
          ? " · 未包含在搜索结果中。" : !row ? " · 不在当前页。" : "。");
    if ($("transcript-playback-status").textContent !== message) $("transcript-playback-status").textContent = message;
  }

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
    rows = new Map(); highlighted = null;
    for (const segment of matches.slice(offset, offset + PAGE_SIZE)) {
      const row = document.createElement("article"); row.className = "transcript-segment";
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary";
      button.textContent = `${segment.start_seconds.toFixed(1)}–${segment.end_seconds.toFixed(1)} 秒 · 片段 ${segment.index + 1}`;
      button.setAttribute("aria-label", `定位回放原始片段 ${segment.index + 1}，${segment.start_seconds.toFixed(1)} 秒`);
      button.addEventListener("click", () => seek(segment, current));
      const quote = document.createElement("p"); quote.textContent = segment.text;
      row.append(button, quote); fragment.append(row); rows.set(segment.index, row);
    }
    $("transcript-segments").replaceChildren(fragment);
    $("transcript-search-info").textContent = !segments.length ? "没有可浏览的转录片段。"
      : !matches.length ? `没有匹配片段 · 共 ${segments.length} 个原始片段。`
        : `匹配 ${matches.length} / ${segments.length} 个片段 · 显示 ${offset + 1}–${Math.min(offset + PAGE_SIZE, matches.length)} · 第 ${page + 1} / ${Math.ceil(matches.length / PAGE_SIZE)} 页`;
    $("transcript-prev").disabled = page === 0;
    $("transcript-next").disabled = offset + PAGE_SIZE >= matches.length;
    $("transcript-search-clear").disabled = !$("transcript-search").value;
    updatePlayback();
  }

  function filter() {
    const query = $("transcript-search").value.trim().toLowerCase();
    matches = query ? segments.filter(segment => segment.searchText.includes(query)) : segments;
    positions = new Map(matches.map((segment, index) => [segment.index, index]));
    page = 0; render();
  }
  $("transcript-search").addEventListener("input", filter);
  $("transcript-search-clear").addEventListener("click", () => {
    $("transcript-search").value = ""; filter(); $("transcript-search").focus();
  });
  $("transcript-prev").addEventListener("click", () => {
    if (page > 0) { $("transcript-follow").checked = false; page--; render(); }
  });
  $("transcript-next").addEventListener("click", () => {
    if ((page + 1) * PAGE_SIZE < matches.length) { $("transcript-follow").checked = false; page++; render(); }
  });
  $("transcript-follow").addEventListener("change", updatePlayback);
  for (const event of ["timeupdate", "seeked", "loadedmetadata", "emptied", "error"]) {
    $("audio-player").addEventListener(event, updatePlayback);
  }
  window.addEventListener("transcript-snapshot", event => {
    generation++; seekGeneration++;
    segments = (event.detail?.segments || []).map((segment, index) => ({
      text: segment.text, start_seconds: segment.start_seconds, end_seconds: segment.end_seconds,
      index, searchText: segment.text.toLowerCase()
    }));
    lookup = window.LectureTranscriptTimeline.createLookup(segments);
    $("transcript-follow").checked = false;
    $("transcript-search").value = ""; $("transcript-search").disabled = !segments.length;
    $("transcript-seek-status").textContent = "";
    filter();
  });
  render();
})();

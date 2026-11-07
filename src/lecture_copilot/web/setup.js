"use strict";
(() => {
  const $ = id => document.getElementById(id);
  let owner = null;
  $("setup-refresh").addEventListener("click", async () => {
    owner?.abort(); owner = new AbortController(); const current = owner;
    $("setup-status").textContent = "正在检查服务端依赖与配置…"; $("setup-results").replaceChildren();
    try {
      const response = await fetch('/ui/setup', {cache: 'no-store', redirect: 'error', signal: AbortSignal.any([current.signal, AbortSignal.timeout(10000)])});
      if (!response.ok || response.headers.get('Content-Type')?.split(';')[0] !== 'application/json') throw new Error('配置检查读取失败。');
      const value = await window.LectureClassroomSummaryClient.readJSON(response, current.signal, 32768, '配置检查'), ids = ['ingestion', 'asr', 'translation', 'summary'];
      if (value.schema_version !== '1' || value.scope !== 'configuration_presence_only' || value.inference_tested !== false || value.server_contacted !== false
        || typeof value.note !== 'string' || !Array.isArray(value.components) || value.components.length !== ids.length) throw new Error('配置检查回执无效。');
      for (const [i, item] of value.components.entries()) {
        if (item.id !== ids[i] || typeof item.title !== 'string' || typeof item.available !== 'boolean' || !Array.isArray(item.issues)
          || item.issues.length > 10 || item.issues.some(e => typeof e.message !== 'string') || !Array.isArray(item.actions)
          || item.actions.length > 10 || item.actions.some(e => typeof e !== 'string')) throw new Error('配置检查内容无效。');
      }
      if (owner !== current || current.signal.aborted) return;
      for (const item of value.components) {
        const details = document.createElement('details'), summary = document.createElement('summary');
        summary.textContent = `${item.title} · ${item.available ? '配置检查通过，运行未验证' : '需要设置'}`; details.append(summary);
        const list = document.createElement('ul');
        for (const message of [...item.issues.map(e => e.message), ...item.actions]) { const li = document.createElement('li'); li.textContent = message; list.append(li); }
        details.append(list); $('setup-results').append(details);
      }
      $('setup-status').textContent = value.note;
    } catch (error) { if (owner === current && !current.signal.aborted) $('setup-status').textContent = error.message || '配置检查失败，请重试。'; }
    finally { if (owner === current) owner = null; }
  });
  window.addEventListener('pagehide', () => { owner?.abort(); owner = null; $('setup-results').replaceChildren(); $('setup-status').textContent = ''; });
})();

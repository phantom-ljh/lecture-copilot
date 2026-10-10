"use strict";
(() => {
  const views = [...document.querySelectorAll("[data-workspace-view]")];
  const buttons = [...document.querySelectorAll("[data-workspace-target]")];
  const descriptions = {
    classroom: "先选择英语识别与自动中文，再开始录制。默认每 15 秒保存并处理一段，各模式最长两小时。音频上传至当前服务端；速度取决于网络与服务端处理能力。",
    materials: "上传课件、保存课程并确认术语。课程上下文可用于课堂英文识别。",
    recordings: "用最多五分钟的短录音检查麦克风和周期字幕，也可保存和重新打开处理结果。",
    settings: "检查服务端依赖与模型配置。识别、翻译、摘要可分别配置。",
    all: "全部功能已展开。切换到单个分类可专注当前任务；切换分类不会停止录音或处理。",
  };
  function select(name) {
    if (!Object.hasOwn(descriptions, name)) name = "classroom";
    for (const view of views) view.hidden = name !== "all" && view.dataset.workspaceView !== name;
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.workspaceTarget === name));
    if (name === "all") document.querySelectorAll(".workspace-secondary").forEach(detail => { detail.open = true; });
    document.getElementById("workspace-view-description").textContent = descriptions[name];
  }
  buttons.forEach(button => button.addEventListener("click", () => select(button.dataset.workspaceTarget)));
  select("classroom");
})();

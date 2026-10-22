"use strict";
(() => {
  const $ = id => document.getElementById(id), chosen = new Map(), blockers = new Map();
  let snapshot = null;
  const identity = value => value ? `${value.course_id}:${value.course_version}:${value.content_fingerprint}` : null;
  const key = item => `${item.category}:${item.item_index}`;
  const label = item => item.label.trim().replace(/\s+/gu, " ");
  const count = () => Array.from([...chosen.values()].map(label).join(", ")).length;
  function status() {
    $("course-hint-status").textContent = snapshot
      ? `已选 ${chosen.size} / 16 个术语，${count()} / 400 字符。绑定或开课后不可更换。`
      : "先保存课程并确认术语。";
    $("course-hint-picker").disabled = [...blockers.values()].some(Boolean);
  }
  window.addEventListener("course-hint-snapshot", event => {
    const next = event.detail;
    if (identity(next) === identity(snapshot)) return;
    snapshot = next ? structuredClone(next) : null;
    chosen.clear(); $("course-hint-options").replaceChildren();
    for (const item of snapshot?.hint_items ?? []) {
      const row = document.createElement("label"), box = document.createElement("input"), text = document.createElement("span");
      row.className = "candidate-option"; box.type = "checkbox";
      text.textContent = `${label(item)} · ${item.category === "glossary" ? "术语" : "缩写"} ${item.item_index + 1}`;
      box.addEventListener("change", () => {
        if (box.checked) chosen.set(key(item), item); else chosen.delete(key(item));
        if (chosen.size > 16 || count() > 400) {
          chosen.delete(key(item)); box.checked = false; status();
          $("course-hint-status").textContent += " 已超出上限，请减少所选术语。";
        } else status();
      });
      row.append(box, text); $("course-hint-options").append(row);
    }
    status();
    if (snapshot && !snapshot.hint_items?.length) $("course-hint-status").textContent = "当前课程还没有已确认术语，请先在课件中确认。";
  });
  for (const name of ["classroom-workspace-busy", "classroom-live-state"]) {
    window.addEventListener(name, event => { blockers.set(name, !!event.detail); status(); });
  }
  window.LectureCourseHintPicker = {
    selection(course) {
      if (identity(course) !== identity(snapshot) || !chosen.size)
        throw new Error("请在“更多选项”的术语范围中勾选本节课相关词，或关闭术语提示。");
      return [...chosen.values()].map(({category, item_index}) => ({category, item_index}));
    },
  };
})();

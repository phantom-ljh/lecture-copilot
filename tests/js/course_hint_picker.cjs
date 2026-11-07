const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor() { this.children = []; this.listeners = {}; this.checked = false; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
}
const nodes = Object.fromEntries(['course-hint-options', 'course-hint-picker', 'course-hint-status'].map(id => [id, new Element()]));
const listeners = {};
const window = {addEventListener(name, fn) { listeners[name] = fn; }};
vm.runInNewContext(fs.readFileSync('src/lecture_copilot/web/course-hint-picker.js', 'utf8'), {
  window, document: {getElementById: id => nodes[id], createElement: () => new Element()}, structuredClone,
});
const course = {course_id: 'one', course_version: 2, content_fingerprint: 'a',
  hint_items: Array.from({length: 18}, (_, i) => ({category: 'glossary', item_index: i, label: `Term${i}`}))};
const emit = (name, detail) => listeners[name]({detail});
const choose = i => { const box = nodes['course-hint-options'].children[i].children[0]; box.checked = true; box.listeners.change(); };
emit('course-hint-snapshot', course);
assert.throws(() => window.LectureCourseHintPicker.selection(course), /勾选/);
choose(17);
assert.equal(JSON.stringify(window.LectureCourseHintPicker.selection(course)), '[{"category":"glossary","item_index":17}]');
emit('course-hint-snapshot', structuredClone(course)); // Busy state re-emits same course: preserve choices.
assert.equal(window.LectureCourseHintPicker.selection(course).length, 1);
for (let i = 0; i < 16; i++) choose(i);
assert.equal(window.LectureCourseHintPicker.selection(course).length, 16);
assert.equal(nodes['course-hint-options'].children[15].children[0].checked, false);
emit('classroom-workspace-busy', true); emit('classroom-live-state', false);
assert.equal(nodes['course-hint-picker'].disabled, true);
emit('classroom-workspace-busy', false);
assert.equal(nodes['course-hint-picker'].disabled, false);
emit('course-hint-snapshot', {...course, course_version: 3});
assert.throws(() => window.LectureCourseHintPicker.selection(course), /勾选/);
emit('course-hint-snapshot', null);
assert.equal(nodes['course-hint-options'].children.length, 0);
const long = {...course, hint_items: Array.from({length: 4}, (_, i) => ({category: 'glossary', item_index: i, label: `${i}`.repeat(110)}))};
emit('course-hint-snapshot', long);
for (let i = 0; i < 4; i++) choose(i);
assert.equal(window.LectureCourseHintPicker.selection(long).length, 3);
assert.match(nodes['course-hint-status'].textContent, /超出上限/);
console.log('Scoped hint picker checks passed');

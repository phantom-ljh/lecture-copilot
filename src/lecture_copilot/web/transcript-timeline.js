"use strict";
((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.LectureTranscriptTimeline = api;
})(globalThis, () => {
  function createLookup(segments) {
    if (!Array.isArray(segments) || segments.length > 5000) throw new RangeError("invalid segment count");
    const events = [], active = new Set(), stack = [], spans = [];
    let previousStart = 0;
    segments.forEach((segment, index) => {
      const start = segment.start_seconds, end = segment.end_seconds;
      if (!Number.isFinite(start) || !Number.isFinite(end) || start < previousStart || end < start) {
        throw new RangeError("invalid ordered timestamps");
      }
      previousStart = start;
      if (end > start) events.push({time: start, index, start: true}, {time: end, index, start: false});
    });
    events.sort((a, b) => a.time - b.time || a.index - b.index);
    // Ordered source starts make new indices the highest-priority candidates.
    // Lazy removal also lets an earlier covering interval resume after overlaps end.
    for (let i = 0; i < events.length;) {
      const time = events[i].time;
      while (i < events.length && events[i].time === time) {
        const event = events[i++];
        if (event.start) { active.add(event.index); stack.push(event.index); }
        else active.delete(event.index);
      }
      while (stack.length && !active.has(stack.at(-1))) stack.pop();
      if (i < events.length && stack.length) {
        const index = stack.at(-1), end = events[i].time, previous = spans.at(-1);
        if (previous?.index === index && previous.end === time) previous.end = end;
        else spans.push({start: time, end, index});
      }
    }
    return time => {
      if (!Number.isFinite(time) || time < 0) return -1;
      let left = 0, right = spans.length;
      while (left < right) {
        const middle = Math.floor((left + right) / 2);
        if (spans[middle].start <= time) left = middle + 1;
        else right = middle;
      }
      const span = spans[left - 1];
      return span && time < span.end ? span.index : -1;
    };
  }
  return {createLookup};
});

'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {createLookup} = require('../../src/lecture_copilot/web/transcript-timeline.js');
const segment = (start, end) => ({start_seconds: start, end_seconds: end});

test('half-open intervals preserve gaps, shared boundaries and zero-duration segments', () => {
  const find = createLookup([segment(1, 3), segment(3, 5), segment(5, 5), segment(7, 8)]);
  for (const [time, expected] of [[0,-1], [1,0], [2.99,0], [3,1], [5,-1], [6,-1], [7,3], [8,-1]]) {
    assert.equal(find(time), expected);
  }
  for (const time of [-1, NaN, Infinity, -Infinity, '3', null]) assert.equal(find(time), -1);
  assert.equal(createLookup([])(0), -1);
});

test('overlap selects latest start, then later source index, and resumes earlier covering segment', () => {
  const find = createLookup([segment(0,20), segment(2,10), segment(2,4), segment(3,5)]);
  for (const [time, expected] of [[0,0], [2,2], [3,3], [4,3], [5,1], [10,0], [19,0], [20,-1]]) {
    assert.equal(find(time), expected);
  }
});

test('deterministic random interval collections match independent direct interval selection', () => {
  let seed = 173;
  function random() { seed = (seed * 1664525 + 1013904223) >>> 0; return seed; }
  for (let trial = 0; trial < 100; trial++) {
    let start = 0;
    const input = Array.from({length: 100}, () => {
      start += random() % 4;
      return segment(start, start + random() % 20);
    });
    const original = JSON.stringify(input), find = createLookup(input);
    for (let time = 0; time < 180; time += 0.25) {
      let expected = -1;
      input.forEach((item, index) => {
        if (item.start_seconds <= time && time < item.end_seconds) expected = index;
      });
      assert.equal(find(time), expected);
    }
    assert.equal(JSON.stringify(input), original);
  }
});

test('5,000 nested intervals resume the covering source after short intervals end', () => {
  const input = [segment(0,300), ...Array.from({length:4999}, (_, i) => segment((i+1)/20, (i+1)/20+0.01))];
  const find = createLookup(input);
  assert.equal(find(200), 4000);
  assert.equal(find(200.02), 0);
  assert.equal(find(299), 0);
  assert.equal(find(300), -1);
});

test('rejects over-budget, unordered, reversed, negative and nonfinite input', () => {
  for (const input of [null, Array(5001).fill(segment(0,1)), [segment(2,3),segment(1,4)],
    [segment(-1,1)], [segment(1,0)], [segment(0,NaN)], [segment(Infinity,Infinity)]]) {
    assert.throws(() => createLookup(input), RangeError);
  }
});

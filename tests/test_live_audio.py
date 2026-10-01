"""Deterministic browser audio DSP contract, without a microphone or ASR model."""

import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "lecture_copilot" / "web"


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for audio DSP verification")
def test_pcm_processor_channel_mix_clipping_variable_blocks_and_silence():
    script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
let Processor; const batches = [];
const scope = {
  AudioWorkletProcessor: class {constructor() {this.port = {postMessage(buffer) {
    batches.push(new Int16Array(structuredClone(buffer, {transfer: [buffer]})));
  }};}},
  registerProcessor(name, type) {assert.equal(name, 'lecture-pcm'); Processor = type;},
  Int16Array, Math,
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), scope);
const processor = new Processor();
assert.equal(processor.process([[]]), true);
const stereo = [new Float32Array([2, -2, 0.5, -0.5]), new Float32Array([2, -2, -0.5, 0.5])];
processor.process([stereo]);
const output = new Float32Array(4096);
processor.process([[new Float32Array(4092).fill(0.5)]], [[output]]);
assert.equal(batches.length, 1);
assert.deepEqual([...batches[0].slice(0, 5)], [32767, -32768, 0, 0, 16384]);
assert.ok(output.every(value => value === 0)); // Never echo the microphone.
// Transfer detaches the old buffer; a second batch must allocate a new buffer.
processor.process([[new Float32Array(8192).fill(-0.5)]]);
assert.equal(batches.length, 3);
assert.ok(batches[1].every(value => value === -16384));
"""
    subprocess.run(
        ["node", "-e", script, str(WEB / "pcm-capture.js")],
        check=True,
        capture_output=True,
        timeout=10,
    )

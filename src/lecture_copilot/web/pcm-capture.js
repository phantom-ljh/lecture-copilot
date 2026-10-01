"use strict";
class LecturePCM extends AudioWorkletProcessor {
  constructor() { super(); this.buffer = new Int16Array(4096); this.used = 0; }
  process(inputs) {
    const channels = inputs[0];
    if (!channels?.length) return true;
    for (let i = 0; i < channels[0].length; i++) {
      let sample = 0;
      for (const channel of channels) sample += channel[i];
      sample = Math.max(-1, Math.min(1, sample / channels.length));
      this.buffer[this.used++] = Math.round(sample * (sample < 0 ? 32768 : 32767));
      if (this.used === this.buffer.length) {
        this.port.postMessage(this.buffer.buffer, [this.buffer.buffer]);
        this.buffer = new Int16Array(4096); this.used = 0;
      }
    }
    // No output is written: microphone audio is never played through speakers.
    return true;
  }
}
registerProcessor("lecture-pcm", LecturePCM);

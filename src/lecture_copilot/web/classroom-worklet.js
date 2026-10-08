/* Independent PCM segments. The stop acknowledgement follows every captured sample. */
"use strict";
class ClassroomPCM extends AudioWorkletProcessor {
  constructor(options = {}) {
    super();
    const seconds = options.processorOptions?.segmentSeconds ?? 30;
    if (![10, 15, 30].includes(seconds)) throw new Error("Unsupported segment duration");
    this.segmentSamples = sampleRate * seconds; this.maxSamples = sampleRate * (seconds === 30 ? 7200 : 3600);
    this.buffer = new Int16Array(this.segmentSamples); this.used = 0;
    this.total = 0; this.stopped = false; this.credits = 3;
    this.port.onmessage = (event) => {
      if (event.data === "saved") this.credits = Math.min(3, this.credits + 1);
      if (event.data === "stop") {
        this.stopped = true; this.emit(); this.port.postMessage({type: "stopped"});
      }
    };
  }
  emit() {
    if (!this.used) return;
    const buffer = this.used === this.buffer.length ? this.buffer : this.buffer.slice(0, this.used);
    this.credits--;
    this.port.postMessage({type: "samples", buffer: buffer.buffer}, [buffer.buffer]);
    this.buffer = new Int16Array(this.segmentSamples); this.used = 0;
  }
  process(inputs) {
    if (this.stopped) return true;
    const channels = inputs[0];
    if (!channels?.length) return true;
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0;
      for (const channel of channels) value += channel[i];
      value = Math.max(-1, Math.min(1, value / channels.length));
      this.buffer[this.used++] = Math.round(value * (value < 0 ? 32768 : 32767));
      this.total++;
      if (this.used === this.buffer.length) {
        this.emit();
        if (this.credits === 0) {
          this.stopped = true; this.port.postMessage({type: "backpressure"}); break;
        }
      }
      if (this.total === this.maxSamples) {
        this.stopped = true; this.emit(); this.port.postMessage({type: "limit"}); break;
      }
    }
    return true; // Output remains silence: no microphone monitoring feedback.
  }
}
registerProcessor("classroom-pcm", ClassroomPCM);

/* Independent PCM segments. The stop acknowledgement follows every captured sample. */
"use strict";
class ClassroomPCM extends AudioWorkletProcessor {
  constructor(options = {}) {
    super();
    const seconds = options.processorOptions?.segmentSeconds ?? 30;
    if (![10, 15, 30].includes(seconds)) throw new Error("Unsupported segment duration");
    this.segmentSamples = sampleRate * seconds; this.maxSamples = sampleRate * 7200;
    this.previewEnabled = options.processorOptions?.preview === true;
    this.previewCredits = 1;
    this.previewBuffer = this.previewEnabled ? new Int16Array(sampleRate * 9) : null;
    this.buffer = new Int16Array(this.segmentSamples); this.used = 0;
    this.energy = 0; this.clipped = 0; this.invalid = 0;
    this.total = 0; this.stopped = false; this.credits = 3;
    this.port.onmessage = (event) => {
      if (event.data === "saved") this.credits = Math.min(3, this.credits + 1);
      if (event.data === "preview-done") this.previewCredits = 1;
      if (event.data === "stop") {
        this.stopped = true; this.emit(); this.port.postMessage({type: "stopped"});
      }
    };
  }
  emit() {
    if (!this.used) return;
    const buffer = this.used === this.buffer.length ? this.buffer : this.buffer.slice(0, this.used);
    this.credits--;
    const quality = {sample_count: this.used, rms: Math.sqrt(this.energy / this.used),
      clipped_samples: this.clipped, invalid_samples: this.invalid};
    this.port.postMessage({type: "samples", buffer: buffer.buffer, quality}, [buffer.buffer]);
    this.energy = 0; this.clipped = 0; this.invalid = 0;
    this.buffer = new Int16Array(this.segmentSamples); this.used = 0;
  }
  process(inputs) {
    if (this.stopped) return true;
    const channels = inputs[0];
    if (!channels?.length) return true;
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0;
      for (const channel of channels) value += channel[i];
      value /= channels.length;
      if (!Number.isFinite(value)) { this.invalid++; value = 0; }
      if (Math.abs(value) >= 0.999) this.clipped++;
      value = Math.max(-1, Math.min(1, value));
      this.energy += value * value;
      this.buffer[this.used++] = Math.round(value * (value < 0 ? 32768 : 32767));
      if (this.previewBuffer) this.previewBuffer[this.total % this.previewBuffer.length] = this.buffer[this.used - 1];
      this.total++;
      if (this.previewEnabled && this.total % (sampleRate * 3) === 0 && this.previewCredits > 0) {
        const count = Math.min(this.total, this.previewBuffer.length), preview = new Int16Array(count);
        const start = (this.total - count) % this.previewBuffer.length;
        const first = Math.min(count, this.previewBuffer.length - start);
        preview.set(this.previewBuffer.subarray(start, start + first));
        if (first < count) preview.set(this.previewBuffer.subarray(0, count - first), first);
        this.previewCredits--;
        this.port.postMessage({type: "preview", start_sample: this.total - count,
          buffer: preview.buffer}, [preview.buffer]);
      }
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

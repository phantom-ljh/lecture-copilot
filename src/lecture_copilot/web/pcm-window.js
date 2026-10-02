"use strict";
(() => {
  class PCMWindow {
    constructor(capacity = 30 * 16000) {
      if (!Number.isInteger(capacity) || capacity < 1 || capacity > 30 * 16000) throw new RangeError("PCM capacity");
      this.samples = new Int16Array(capacity); this.capacity = capacity;
      this.count = 0; this.total = 0; this.write = 0;
    }
    append(part) {
      if (!(part instanceof Int16Array)) throw new TypeError("PCM samples");
      if (!part.length) return;
      this.total += part.length;
      if (part.length >= this.capacity) {
        this.samples.set(part.subarray(part.length - this.capacity));
        this.write = 0; this.count = this.capacity; return;
      }
      const first = Math.min(part.length, this.capacity - this.write);
      this.samples.set(part.subarray(0, first), this.write);
      this.samples.set(part.subarray(first), 0);
      this.write = (this.write + part.length) % this.capacity;
      this.count = Math.min(this.capacity, this.count + part.length);
    }
    snapshot() {
      const ordered = new Int16Array(this.count);
      const start = (this.write - this.count + this.capacity) % this.capacity;
      const first = Math.min(this.count, this.capacity - start);
      ordered.set(this.samples.subarray(start, start + first));
      ordered.set(this.samples.subarray(0, this.count - first), first);
      return {samples: ordered, start_sample: this.total - this.count, end_sample: this.total};
    }
  }
  window.LecturePCMWindow = PCMWindow;
})();

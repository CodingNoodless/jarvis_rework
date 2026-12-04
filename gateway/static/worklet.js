// Capture worklet (D66): mic at the context's rate -> 16 kHz mono Int16, posted in ~40 ms chunks.
class Capture16k extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;            // fractional read position into the incoming stream
    this.prev = 0;           // last sample of the previous block, for interpolation
    this.out = new Int16Array(640);
    this.n = 0;
    this.port.onmessage = (e) => { if (e.data === "flush") this.flush(); };
  }
  flush() {
    if (this.n > 0) { this.port.postMessage(this.out.slice(0, this.n).buffer); this.n = 0; }
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    // linear interpolation between samples; index -1 is the previous block's last sample
    while (this.pos < ch.length - 1) {
      const i = Math.floor(this.pos), f = this.pos - i;
      const a = i < 0 ? this.prev : ch[i], b = ch[i + 1];
      const v = Math.max(-1, Math.min(1, a + (b - a) * f));
      this.out[this.n++] = v < 0 ? v * 32768 : v * 32767;
      if (this.n === this.out.length) { this.port.postMessage(this.out.slice().buffer); this.n = 0; }
      this.pos += this.ratio;
    }
    this.pos -= ch.length;
    this.prev = ch[ch.length - 1];
    return true;
  }
}
registerProcessor("capture-16k", Capture16k);

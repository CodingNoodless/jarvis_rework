// JarvisAudio (D66): the phone's mic and speaker behind one small interface, so tests can swap
// it (window.JarvisAudioFactory). It uses whatever audio route iOS picks: the glasses when
// they're connected to the phone as a Bluetooth headset.
(function () {
  "use strict";

  function toInt16From(float32, ratio, state) {
    // fallback path (no AudioWorklet): same resampling as worklet.js
    const out = [];
    while (state.pos < float32.length - 1) {
      const i = Math.floor(state.pos), f = state.pos - i;
      const a = i < 0 ? state.prev : float32[i], b = float32[i + 1];
      const v = Math.max(-1, Math.min(1, a + (b - a) * f));
      out.push(v < 0 ? v * 32768 : v * 32767);
      state.pos += ratio;
    }
    state.pos -= float32.length;
    state.prev = float32[float32.length - 1];
    return new Int16Array(out).buffer;
  }

  class WebAudio {
    constructor() {
      this.ctx = null; this.stream = null; this.node = null; this.capturing = false;
      this.onChunk = null; this.sources = new Set(); this.next = 0;
      this.onPlayStart = null; this.onIdle = null; this.micLabel = "";
      this._startedThisUtterance = false;
    }
    get outputLabel() {
      // iOS doesn't tell web pages the output device; it follows the system route
      return /bluetooth|ray-?ban|meta|airpods|headset|hands-?free|wh-|buds/i.test(this.micLabel)
        ? "the Bluetooth headset (same route as the mic)" : "iPhone audio route";
    }
    async open() {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!this.ctx) this.ctx = new AC();
      if (this.ctx.state !== "running") await this.ctx.resume();
      if (navigator.audioSession) { try { navigator.audioSession.type = "play-and-record"; } catch (e) {} }
      if (!this.stream || this.stream.getAudioTracks().every((t) => t.readyState === "ended")) {
        this.stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
        });
        const track = this.stream.getAudioTracks()[0];
        this.micLabel = (track && track.label) || "microphone";
        const ts = (track && track.getSettings && track.getSettings()) || {};
        // O59: the rates and processing iOS actually applied, so a mismatch shows in the log
        this.info = { ctx_rate: this.ctx.sampleRate, track_rate: ts.sampleRate || 0,
          channels: ts.channelCount || 0, echo_cancellation: ts.echoCancellation,
          noise_suppression: ts.noiseSuppression, auto_gain: ts.autoGainControl,
          ua: navigator.userAgent.slice(0, 120) };
        const src = this.ctx.createMediaStreamSource(this.stream);
        if (this.ctx.audioWorklet) {
          if (!this._module) { await this.ctx.audioWorklet.addModule("/static/worklet.js"); this._module = true; }
          this.node = new AudioWorkletNode(this.ctx, "capture-16k");
          this.node.port.onmessage = (e) => { if (this.capturing && this.onChunk) this.onChunk(e.data); };
          src.connect(this.node);
        } else {
          const proc = this.ctx.createScriptProcessor(2048, 1, 1);
          const st = { pos: 0, prev: 0 }, ratio = this.ctx.sampleRate / 16000;
          proc.onaudioprocess = (e) => {
            const buf = toInt16From(e.inputBuffer.getChannelData(0), ratio, st);
            if (this.capturing && this.onChunk) this.onChunk(buf);
          };
          src.connect(proc); proc.connect(this.ctx.destination);
          this.node = proc;
        }
      }
      return { mic: this.micLabel, output: this.outputLabel };
    }
    startCapture(onChunk) { this.onChunk = onChunk; this.capturing = true; }
    stopCapture() {
      if (this.node && this.node.port) this.node.port.postMessage("flush");
      // the flush arrives as one more chunk; stop sending shortly after
      return new Promise((r) => setTimeout(() => { this.capturing = false; r(); }, 25));
    }
    beginUtterance() { this._startedThisUtterance = false; }
    play(int16buf, rate) {
      const pcm = new Int16Array(int16buf);
      if (!pcm.length) return;
      const ab = this.ctx.createBuffer(1, pcm.length, rate);
      const ch = ab.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
      const s = this.ctx.createBufferSource();
      s.buffer = ab; s.connect(this.ctx.destination);
      const at = Math.max(this.ctx.currentTime + 0.02, this.next);
      s.start(at); this.next = at + ab.duration;
      this.sources.add(s);
      s.onended = () => { this.sources.delete(s); if (!this.sources.size && this.onIdle) this.onIdle(); };
      if (!this._startedThisUtterance) {
        this._startedThisUtterance = true;
        const delayMs = (at - this.ctx.currentTime) * 1000;
        setTimeout(() => this.onPlayStart && this.onPlayStart(), Math.max(0, delayMs));
      }
    }
    stopPlayback() {
      for (const s of this.sources) { try { s.stop(); } catch (e) {} }
      this.sources.clear(); this.next = 0;
    }
    get playing() { return this.sources.size > 0; }
    releaseMic() {
      if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
      if (this.node) { try { this.node.disconnect(); } catch (e) {} }
      this.stream = null; this.node = null; this.capturing = false;
    }
  }

  window.JarvisWebAudio = WebAudio;
  // tests may supply a factory (a fake mic, or no Web Audio at all on WebKit for Windows)
  window.JarvisAudio = window.JarvisAudioFactory ? window.JarvisAudioFactory(WebAudio) : new WebAudio();
})();

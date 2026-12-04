// WebKit for Windows has no Web Audio: a pure fake JarvisAudio for protocol and UI tests.
window.JarvisAudioFactory = function () {
  const fa = {
    micLabel: "Fake Mic (Ray-Ban Meta)", onPlayStart: null, onIdle: null, played: 0, stopped: 0,
    playingNow: false, timer: null, cap: null, started: false,
    get outputLabel() { return "test speaker"; },
    async open() { return { mic: this.micLabel, output: this.outputLabel }; },
    startCapture(cb) { this.cap = setInterval(() => cb(new Int16Array(640).fill(1000).buffer), 40); },
    stopCapture() { clearInterval(this.cap); return Promise.resolve(); },
    beginUtterance() { this.started = false; },
    play(buf, rate) {
      this.played++; this.playingNow = true;
      if (!this.started) { this.started = true; setTimeout(() => this.onPlayStart && this.onPlayStart(), 0); }
      clearTimeout(this.timer);
      const ms = (new Int16Array(buf).length / rate) * 1000;
      this.timer = setTimeout(() => { this.playingNow = false; this.onIdle && this.onIdle(); }, ms + 50);
    },
    stopPlayback() { clearTimeout(this.timer); this.playingNow = false; this.stopped++; },
    get playing() { return this.playingNow; },
    releaseMic() {},
  };
  window.__fakeAudio = fa;
  return fa;
};

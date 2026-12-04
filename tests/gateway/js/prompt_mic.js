// Chromium: the real Web Audio playback path, with the mic replaced by an exact prompt
// (window.__promptPcm, 16 kHz Int16) streamed in real time while the button is held.
window.JarvisAudioFactory = function (WebAudio) {
  class PromptMic extends WebAudio {
    async open() {
      if (!this.ctx) this.ctx = new AudioContext();
      if (this.ctx.state !== "running") await this.ctx.resume();
      this.micLabel = "Prompt mic (test)";
      return { mic: this.micLabel, output: this.outputLabel };
    }
    startCapture(cb) {
      const pcm = window.__promptPcm || new Int16Array(0);
      let i = 0;
      this.capturing = true;
      this.capTimer = setInterval(() => {
        if (i >= pcm.length) { clearInterval(this.capTimer); return; }
        cb(pcm.slice(i, i + 640).buffer); i += 640;
      }, 40);
    }
    stopCapture() { clearInterval(this.capTimer); this.capturing = false; return Promise.resolve(); }
  }
  const a = new PromptMic();
  window.__fakeAudio = a;
  return a;
};

// JARVIS phone client (D66): tap-to-talk over one WebSocket to the Core's gateway.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const audio = window.JarvisAudio;
  const TOKEN_KEY = "jarvis.token";
  const MIN_HOLD_MS = 250;           // shorter is a tap (interrupt), not speech
  const PING_MS = 15000, PONG_WAIT_MS = 8000;

  const ui = { dot: $("dot"), status: $("status"), route: $("route"), log: $("log"),
               talk: $("talk"), label: $("talkLabel"), hint: $("hint"), metric: $("metric"),
               pair: $("pair"), pairCode: $("pairCode"), pairMsg: $("pairMsg") };

  const st = { ws: null, ready: false, state: "offline", backoff: 500, retry: null,
               holding: false, downAt: 0, interrupted: false, releasedAt: 0, waitingAudio: false,
               turnRate: 22050, pingTimer: null, pongTimer: null, wakeLock: null, opened: false };
  window.__jarvis = st;  // for tests

  // --- status ---------------------------------------------------------------------------
  const LABELS = { offline: "Offline", connected: "Connected", idle: "Connected",
                   listening: "Listening", thinking: "Thinking", speaking: "Speaking" };
  function setState(s) {
    st.state = s;
    const cls = s === "idle" ? "connected" : s;
    ui.dot.className = "dot " + cls;
    ui.status.textContent = LABELS[s] || s;
    const busy = s === "thinking" || s === "speaking";
    ui.talk.classList.toggle("busy", busy);
    ui.label.textContent = st.holding ? "Release to send" : busy ? "Tap to stop" : "Hold to talk";
    ui.talk.disabled = s === "offline";
    document.body.dataset.state = s;
  }

  // --- messages on screen (D51: steps, commands and code shown in full) -----------------
  function esc(s) { return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  function render(text) {
    const parts = text.split(/```[a-zA-Z0-9_+-]*\n?/);
    return parts.map((p, i) => i % 2 ? "<pre><code>" + esc(p.replace(/\n$/, "")) + "</code></pre>"
      : esc(p).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")).join("");
  }
  function add(kind, text) {
    const div = document.createElement("div");
    div.className = "msg " + kind;
    if (kind === "jarvis") div.innerHTML = render(text); else div.textContent = text;
    ui.log.appendChild(div);
    ui.log.scrollTop = ui.log.scrollHeight;
    return div;
  }

  // --- connection -------------------------------------------------------------------------
  function connect() {
    clearTimeout(st.retry);
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) { showPair(); return; }
    if (st.ws && (st.ws.readyState === 0 || st.ws.readyState === 1)) return;
    const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.binaryType = "arraybuffer";
    st.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "hello", token, mic: audio.micLabel || "" }));
    ws.onmessage = (e) => onMessage(e.data);
    ws.onclose = (e) => {
      if (st.ws !== ws) return;
      st.ready = false; st.ws = null; stopPing(); setState("offline");
      if (e.code === 4401) { localStorage.removeItem(TOKEN_KEY); showPair(); return; }
      st.retry = setTimeout(connect, st.backoff);
      st.backoff = Math.min(st.backoff * 2, 10000);
    };
    ws.onerror = () => { try { ws.close(); } catch (e) {} };
  }
  function send(obj) { if (st.ws && st.ws.readyState === 1) st.ws.send(typeof obj === "string" ? obj : JSON.stringify(obj)); }
  function sendBytes(buf) { if (st.ws && st.ws.readyState === 1 && st.ready) st.ws.send(buf); }

  function startPing() {
    stopPing();
    st.pingTimer = setInterval(() => {
      send({ type: "ping" });
      clearTimeout(st.pongTimer);
      st.pongTimer = setTimeout(() => { if (st.ws) st.ws.close(); }, PONG_WAIT_MS);  // dead link: reconnect
    }, PING_MS);
  }
  function stopPing() { clearInterval(st.pingTimer); clearTimeout(st.pongTimer); }

  function onMessage(data) {
    if (typeof data !== "string") {
      if (st.state === "offline") return;
      audio.play(data, st.turnRate);
      return;
    }
    const m = JSON.parse(data);
    switch (m.type) {
      case "ready":
        st.ready = true; st.backoff = 500; startPing(); setState("idle"); keepAwake();
        break;
      case "state":
        if (!(m.state === "idle" && audio.playing)) setState(m.state);
        break;
      case "transcript":
        if (m.text) add("you", m.text); else add("note", "(didn't catch that)");
        break;
      case "audio_start":
        st.turnRate = m.sample_rate || 22050; audio.beginUtterance(); setState("speaking");
        break;
      case "audio_end":
        break;
      case "reply":
        if (m.display || m.text) add("jarvis", m.display || m.text);
        break;
      case "error":
        if (m.code === "unpaired") { localStorage.removeItem(TOKEN_KEY); showPair(); }
        else add("note", m.message || "error");
        break;
      case "pong":
        clearTimeout(st.pongTimer);
        break;
    }
  }

  audio.onPlayStart = () => {
    if (!st.waitingAudio) return;
    st.waitingAudio = false;
    const ms = Math.round(performance.now() - st.releasedAt);
    ui.metric.textContent = "first audio " + ms + " ms after release";
    send({ type: "metrics", release_to_audio_ms: ms });
    window.__lastReleaseToAudio = ms;
  };
  audio.onIdle = () => { if (st.state === "speaking") setState("idle"); };

  // --- tap to talk ------------------------------------------------------------------------
  async function openAudio() {
    const r = await audio.open();
    st.opened = true;
    if (audio.info) send(Object.assign({ type: "audio_info" }, audio.info));
    ui.route.textContent = "Mic: " + r.mic + " · Output: " + r.output;
  }
  async function down(e) {
    e.preventDefault();
    if (!st.ready || st.holding) return;
    st.holding = true; st.downAt = performance.now(); st.interrupted = false;
    ui.talk.classList.add("down");
    if (st.state === "thinking" || st.state === "speaking" || audio.playing) {
      audio.stopPlayback(); send({ type: "interrupt" }); st.interrupted = true; st.waitingAudio = false;
    }
    try { await openAudio(); } catch (err) {
      st.holding = false; ui.talk.classList.remove("down");
      add("note", "Microphone unavailable: " + (err && err.message ? err.message : err)); return;
    }
    if (!st.holding) return;  // released while the mic was opening
    send({ type: "start" });
    audio.startCapture((buf) => sendBytes(buf));
    setState("listening");
  }
  async function up(e) {
    e.preventDefault();
    if (!st.holding) return;
    const t = performance.now();  // the user's release: the latency clock starts here
    st.holding = false;
    ui.talk.classList.remove("down");
    const held = t - st.downAt;
    await audio.stopCapture();
    if (held < MIN_HOLD_MS) { send({ type: "cancel" }); setState("idle"); return; }
    st.releasedAt = t;
    st.waitingAudio = true;
    send({ type: "end", t: Date.now() });
    setState("thinking");
  }
  ui.talk.addEventListener("pointerdown", down);
  ui.talk.addEventListener("pointerup", up);
  ui.talk.addEventListener("pointercancel", up);
  ui.talk.addEventListener("pointerleave", (e) => { if (st.holding) up(e); });
  ui.talk.addEventListener("contextmenu", (e) => e.preventDefault());

  // --- pairing ----------------------------------------------------------------------------
  function showPair() { ui.pair.classList.remove("hidden"); setState("offline"); }
  $("pairRequest").addEventListener("click", async () => {
    ui.pairMsg.textContent = "Asking the PC…";
    try {
      const r = await fetch("/api/pair/request", { method: "POST" });
      ui.pairMsg.textContent = (await r.json()).message;
    } catch (e) { ui.pairMsg.textContent = "Can't reach JARVIS. Is the PC on?"; }
  });
  $("pairSend").addEventListener("click", async () => {
    const code = ui.pairCode.value.trim();
    try {
      const r = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, name: "iPhone" }) });
      const j = await r.json();
      if (j.ok) { localStorage.setItem(TOKEN_KEY, j.token); ui.pair.classList.add("hidden"); connect(); }
      else ui.pairMsg.textContent = j.message || "That code didn't match.";
    } catch (e) { ui.pairMsg.textContent = "Can't reach JARVIS."; }
  });

  // --- life on a phone: screen lock, app switch, flaky data ------------------------------
  async function keepAwake() {
    try { if ("wakeLock" in navigator && !st.wakeLock) {
      st.wakeLock = await navigator.wakeLock.request("screen");
      st.wakeLock.addEventListener("release", () => { st.wakeLock = null; });
    } } catch (e) {}
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      st.backoff = 500;
      if (!st.ws) connect(); else if (st.ws.readyState === 1) send({ type: "ping" });
      keepAwake();
    } else {
      if (st.holding) up(new Event("pointerup"));
      if (audio.releaseMic) audio.releaseMic();  // iOS stops it anyway; reopen on next hold
    }
  });
  window.addEventListener("online", () => { st.backoff = 500; connect(); });
  window.addEventListener("pageshow", () => connect());

  setState("offline");
  connect();
})();

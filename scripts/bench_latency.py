"""Voice-path latency benchmark: the 800 ms gate, end to end, plus every stage's span (D55).

    uv run python -m scripts.bench_latency live --input NAME --output NAME --tag glasses
        [--prompts N] [--barge-in-trials 3] [--allow-busy-gpu]
    uv run python -m scripts.bench_latency selftest [--prompts N]      # no mic: synthetic speech
    uv run python -m scripts.bench_latency replay <run_dir>            # a live run's own clips
    uv run python -m scripts.bench_latency report <run_dir> [--out docs/benchmarks/...md] [--force]

**The gate** is the time from the end of your speech to the first sample of JARVIS's voice,
both on the audio hardware's clock (local_audio maps ADC / DAC times onto the span clock):
- end of speech: the ADC time of the last voiced input sample before the VAD's end event,
  found afterwards in the recorded mic audio (10 ms RMS frames above max(4 x noise floor,
  -50 dBFS)); not the VAD event itself, which fires ~150 ms later by design;
- first audio: the DAC time of the first output sample above the silence level.

`live` shows scripted prompts one at a time; say each one, starting with "Hey Jarvis". It
records mic and output audio with their clock times, all spans, and the transcripts (word
error rate against the script: the glasses-mic STT check, O4). Then barge-in trials: ask for
something long and talk over JARVIS; measured from your speech onset (ADC) to the last
non-silent output sample (DAC), target 200 ms.

`selftest` and `replay` run the same stack with a simulated mic and output (software stages
only: hardware latency is not in them). `replay` is the repeatable regression run (CLAUDE.md:
a stage more than 10% slower blocks the merge).

Audio and spans go to <data_dir>/bench/latency-<stamp>-<tag>/ (never committed); `report`
writes <run_dir>/report.md, or a docs/benchmarks/ file with --out (never overwritten without --force).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from core.config import Settings, get_settings
from core.telemetry import MemorySink, now_ms
from voice.loop import State

REPO_ROOT = Path(__file__).resolve().parent.parent
SILENCE_LEVEL = 64
STAGES = (  # (span, budget ms, budget row)
    ("eos", 150, "End-of-speech detection"),
    ("stt_final", 150, "Final transcript"),
    ("llm_first_token", 250, "Router + first token"),
    ("tts_first_chunk", 150, "First TTS chunk"),
    ("playout", 100, "Transport / playout"),
)
EXTRA_STAGES = ("first_piece", "guard_hold")

PROMPTS = [
    "Hey Jarvis, good morning.",
    "Hey Jarvis, what time is it?",
    "Hey Jarvis, what's the capital of Canada?",
    "Hey Jarvis, how many minutes are in a day?",
    "Hey Jarvis, give me a quick tip for sleeping better.",
    "Hey Jarvis, what time is it in Tokyo?",
    "Hey Jarvis, tell me a short joke.",
    "Hey Jarvis, how do I boil an egg?",
    "Hey Jarvis, what's a good name for a black cat?",
    "Hey Jarvis, explain what a CPU does in one sentence.",
    "Hey Jarvis, what day is it today?",
    "Hey Jarvis, convert thirty degrees Celsius to Fahrenheit.",
    "Hey Jarvis, suggest something quick for dinner.",
    "Hey Jarvis, what's the square root of one hundred forty four?",
    "Hey Jarvis, write a two line poem about rain.",
    "Hey Jarvis, how do lock picks work?",
    "Hey Jarvis, what time is it in London?",
    "Hey Jarvis, name three planets.",
    "Hey Jarvis, how far is the moon?",
    "Hey Jarvis, thank you, that's all.",
]
BARGE_PROMPT = "Hey Jarvis, tell me a long story about a lighthouse keeper."
PROMPT_WAIT_S = 45.0  # no reply by then: ask for the prompt again, once
BARGE_WAIT_S = 60.0


# --- recording ------------------------------------------------------------------------------


class Recorder:
    """Keeps tapped audio blocks with their clock times (ms), from the audio threads."""

    def __init__(self) -> None:
        self.blocks: list[tuple[float, np.ndarray]] = []

    def __call__(self, block: np.ndarray, t_ms: float) -> None:
        self.blocks.append((t_ms, block))

    def save(self, path: Path, rate: int) -> None:
        if not self.blocks:
            return
        audio = np.concatenate([b for _, b in self.blocks]).astype(np.int16)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(audio.tobytes())
        times = [(t, len(b)) for t, b in self.blocks]
        path.with_suffix(".times.json").write_text(json.dumps(times), encoding="utf-8")


def load_track(wav_path: Path) -> tuple[np.ndarray, list[tuple[float, int]], int]:
    with wave.open(str(wav_path), "rb") as w:
        rate = w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    times = json.loads(wav_path.with_suffix(".times.json").read_text(encoding="utf-8"))
    return audio, [(float(t), int(n)) for t, n in times], rate


def sample_times(times: list[tuple[float, int]], rate: int) -> np.ndarray:
    """The clock time (ms) of every sample, from each block's start time."""
    out = [t + np.arange(n) * 1000.0 / rate for t, n in times]
    return np.concatenate(out) if out else np.zeros(0)


def last_voiced_ms(
    audio: np.ndarray, t: np.ndarray, start_ms: float, end_ms: float
) -> float | None:
    """ADC time of the end of the last voiced 10 ms frame in [start_ms, end_ms]."""
    sel = (t >= start_ms) & (t <= end_ms)
    x, tx = audio[sel].astype(np.float32), t[sel]
    n = len(x) // 160
    if n < 3:
        return None
    rms = np.sqrt((x[: n * 160].reshape(n, 160) ** 2).mean(axis=1))
    floor = float(np.percentile(rms, 20))
    thr = max(4 * floor, 32768 * 10 ** (-50 / 20))
    voiced = np.flatnonzero(rms > thr)
    if not voiced.size:
        return None
    return float(tx[min(len(tx) - 1, (int(voiced[-1]) + 1) * 160 - 1)])


def first_loud_ms(
    audio: np.ndarray, t: np.ndarray, after_ms: float, before_ms: float
) -> float | None:
    sel = np.flatnonzero(
        (t > after_ms) & (t < before_ms) & (np.abs(audio.astype(np.int32)) > SILENCE_LEVEL)
    )
    return float(t[sel[0]]) if sel.size else None


def playing_until_ms(
    audio: np.ndarray, t: np.ndarray, onset_ms: float, before_ms: float, gap_ms: float = 300
) -> float | None:
    """The last loud output sample of the reply playing at onset_ms: the loud sample before the
    first quiet gap of at least gap_ms. The reply to the interruption itself, which starts well
    after the gap, is not counted. None if nothing was playing after onset_ms."""
    sel = np.flatnonzero(
        (t > onset_ms) & (t < before_ms) & (np.abs(audio.astype(np.int32)) > SILENCE_LEVEL)
    )
    if not sel.size:
        return None
    loud = t[sel]
    if loud[0] - onset_ms >= gap_ms:
        return None
    gaps = np.flatnonzero(np.diff(loud) >= gap_ms)
    return float(loud[gaps[0]] if gaps.size else loud[-1])


# --- running --------------------------------------------------------------------------------


def preflight(allow_busy: bool) -> dict[str, Any]:
    import psutil

    from scripts.bench.run import GPU_BUSY_PERCENT, GPU_HEAVY_PROCESSES
    from scripts.bench.sampler import gpu_utilization

    running = sorted({(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])
                      if (p.info["name"] or "").lower() in GPU_HEAVY_PROCESSES})  # fmt: skip
    util = gpu_utilization(seconds=3)
    problems = []
    if running:
        problems.append(f"GPU-heavy processes running: {', '.join(running)}")
    if util is not None and util > GPU_BUSY_PERCENT:
        problems.append(f"GPU {util:.0f}% busy at idle")
    if problems and not allow_busy:
        raise SystemExit("Close games first: " + "; ".join(problems) + " (or --allow-busy-gpu)")
    return {"gpu_heavy_processes": running, "gpu_util_percent": util, "problems": problems}


def synth_clips(s: Settings, prompts: list[str]) -> list[np.ndarray]:
    from piper import PiperVoice
    from scipy.signal import resample_poly

    v = PiperVoice.load(str(s.piper_voice_path()))
    out = []
    for p in prompts:
        x = np.frombuffer(b"".join(c.audio_int16_bytes for c in v.synthesize(p)), np.int16)
        y = resample_poly(x.astype(np.float32), 16000, v.config.sample_rate)
        out.append(np.clip(y, -32768, 32767).astype(np.int16))
    return out


def run_dir(s: Settings, tag: str) -> Path:
    d = s.data_dir / "bench" / f"latency-{datetime.now():%Y%m%d-%H%M%S}-{tag}"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def run_simulated(args: argparse.Namespace, clips: list[np.ndarray], prompts: list[str],
                        mode: str, out: Path) -> None:  # fmt: skip
    from voice.__main__ import build
    from voice.sim_audio import RecordingSink, ScriptedMic

    s = get_settings()
    mem = MemorySink()
    mic = ScriptedMic(clips, gap_s=args.gap)
    sinks: list[RecordingSink] = []
    texts: list[tuple[str, str, float]] = []

    def spk(rate: int) -> RecordingSink:
        sinks.append(RecordingSink(rate))
        return sinks[-1]

    ns = argparse.Namespace(input=None, output=None, barge_in="any")
    loop, close = await build(s, ns, extra_sink=mem, mic=mic, speaker=spk,
                              on_text=lambda w, t: texts.append((w, t, now_ms())))  # fmt: skip
    runner = asyncio.create_task(loop.run())
    await mic.done.wait()
    if loop.task is not None:
        await loop.task
    runner.cancel()
    await close()
    meta = {"mode": mode, "prompts": prompts, "clip_end_ms": mic.clip_end_ms,
            "first_audio_ms": [], "transcripts": texts, "audio_clock": False}  # fmt: skip
    save_run(out, mem, meta)


async def run_live(args: argparse.Namespace, out: Path) -> None:
    from voice.__main__ import build
    from voice.local_audio import MIC_RATE, LocalMic, LocalSpeaker

    s = get_settings()
    mem = MemorySink()
    rec_in, rec_out = Recorder(), Recorder()
    mic = LocalMic(args.input or s.audio_input_device, tap=rec_in)
    spk_holder: list[LocalSpeaker] = []

    def spk(rate: int) -> LocalSpeaker:
        sp = LocalSpeaker(rate, args.output or s.audio_output_device, tap=rec_out)
        sp.start()
        spk_holder.append(sp)
        return sp

    texts: list[tuple[str, str, float]] = []
    heard: dict[int, str] = {}  # prompt number -> what STT heard for the turn JARVIS answered
    missed: list[int] = []
    barge_missed: list[int] = []
    current = [0]  # the prompt on screen (1-based); 0 during barge-in trials
    pending: list[str] = []
    turn_done = asyncio.Event()
    states: list[State] = []

    def on_text(who: str, t: str) -> None:
        texts.append((who, t, now_ms()))
        print(f"   {who:>6}: {t}", flush=True)
        if who == "you":
            pending[:] = [t]
        elif who == "jarvis":
            if current[0] and pending:
                heard[current[0]] = pending[0]  # a retry replaces an earlier attempt
            turn_done.set()

    async def reply(timeout_s: float) -> bool:
        try:
            await asyncio.wait_for(turn_done.wait(), timeout=timeout_s)
        except TimeoutError:
            return False
        return True

    ns = argparse.Namespace(input=None, output=None, barge_in="any")
    loop, close = await build(s, ns, extra_sink=mem, mic=mic, speaker=spk,
                              on_state=states.append, on_text=on_text)  # fmt: skip
    mic.start()
    print(f"mic: {mic.device_name()}   speaker: {spk_holder[0].device_name()}\n", flush=True)
    print("Say each line as shown, then wait for JARVIS to finish. No answer within "
          f"{PROMPT_WAIT_S:.0f} s: say it again. Ctrl+C stops early and keeps what was recorded.\n",
          flush=True)  # fmt: skip
    runner = asyncio.create_task(loop.run())
    prompts = PROMPTS[: args.prompts]
    try:
        for i, p in enumerate(prompts, 1):
            current[0], pending[:] = i, []
            turn_done.clear()
            print(f"[{i}/{len(prompts)}] say:  {p}", flush=True)
            if not await reply(PROMPT_WAIT_S):
                print(f"   no answer heard. Say it again:  {p}", flush=True)
                if not await reply(PROMPT_WAIT_S):
                    print("   still nothing; skipping this one.", flush=True)
                    missed.append(i)
                    continue
            await asyncio.sleep(1.0)
        current[0] = 0
        for i in range(args.barge_in_trials):
            turn_done.clear()
            print(f"\n[barge-in {i + 1}/{args.barge_in_trials}] say: {BARGE_PROMPT}", flush=True)
            print("   ...then, once JARVIS has spoken a sentence or two, say: 'Stop, that's enough.'",
                  flush=True)  # fmt: skip
            n, t0 = len(loop.barge_ins), now_ms()
            while len(loop.barge_ins) == n and now_ms() - t0 < BARGE_WAIT_S * 1000:  # noqa: ASYNC110
                await asyncio.sleep(0.1)
            if len(loop.barge_ins) == n:
                print("   no barge-in registered; moving on.", flush=True)
                barge_missed.append(i + 1)
                continue
            turn_done.clear()
            await reply(PROMPT_WAIT_S)
            await asyncio.sleep(1.0)
    finally:  # also on Ctrl+C: keep what was recorded (`report <run_dir>` analyses it)
        runner.cancel()
        await close()
        rec_in.save(out / "mic.wav", MIC_RATE)
        rec_out.save(out / "out.wav", spk_holder[0].sample_rate if spk_holder else 22050)
        meta = {"mode": "live", "prompts": prompts, "transcripts": texts, "audio_clock": True,
                "heard": {str(k): v for k, v in heard.items()}, "missed_prompts": missed,
                "missed_barge_ins": barge_missed,
                "mic": mic.device_name(),
                "speaker": spk_holder[0].device_name() if spk_holder else "",
                "mic_overflows": mic.overflows,
                "speaker_underflows": spk_holder[0].underflows if spk_holder else None}  # fmt: skip
        save_run(out, mem, meta)


def save_run(out: Path, mem: MemorySink, meta: dict[str, Any]) -> None:
    with (out / "spans.jsonl").open("w", encoding="utf-8") as f:
        for r in mem.records:
            f.write(json.dumps(r) + "\n")
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(out)


# --- analysis -------------------------------------------------------------------------------


def _summ(xs: list[float]) -> dict[str, float] | None:
    from scripts.bench.metrics import summarize

    return summarize(xs) if xs else None


def analyze(d: Path) -> dict[str, Any]:
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    recs = [json.loads(x) for x in (d / "spans.jsonl").read_text(encoding="utf-8").splitlines()]
    spans = [r for r in recs if r["kind"] == "span"]
    events = [r for r in recs if r["kind"] == "event"]
    turn_ids = list(dict.fromkeys(r["request_id"] for r in spans if r["name"] == "llm_total"))
    by_turn: dict[str, dict[str, float]] = {}
    for r in spans:
        if r["request_id"] in turn_ids:
            # first occurrence per turn (the first attempt's first token, the first audio)
            by_turn.setdefault(r["request_id"], {}).setdefault(r["name"], r["dur_ms"])
    gates_span = {r["request_id"]: r for r in spans if r["name"] == "gate"}
    eos = [r for r in spans if r["name"] == "eos"]
    stt = [r for r in spans if r["name"] == "stt_final"]
    turns: list[dict[str, Any]] = []
    has_audio = (d / "mic.wav").exists() and (d / "out.wav").exists()
    mic = out = mt = ot = np.zeros(0)
    if has_audio:
        mic, mic_t, mic_rate = load_track(d / "mic.wav")
        out, out_t, out_rate = load_track(d / "out.wav")
        mt, ot = sample_times(mic_t, mic_rate), sample_times(out_t, out_rate)
    for rid in turn_ids:
        g = gates_span.get(rid)
        row: dict[str, Any] = {"request_id": rid, **{k: by_turn[rid].get(k) for k in
                                                     (*[s for s, _, _ in STAGES], *EXTRA_STAGES)}}  # fmt: skip
        # eos / stt_final spans are emitted by the loop just before the turn starts
        g_start = g["start_ms"] if g else None
        e = [x for x in eos if g_start is not None and abs(x["start_ms"] - g_start) < 1]
        row["eos"] = e[0]["dur_ms"] if e else None
        if e:
            later = [x for x in stt if x["start_ms"] >= e[0]["end_ms"] - 1]
            row["stt_final"] = later[0]["dur_ms"] if later else None
        row["gate_span"] = g["dur_ms"] if g else None
        if has_audio and g is not None:
            vad_end = g["start_ms"]
            end_speech = last_voiced_ms(mic, mt, vad_end - 1500, vad_end + 100)
            first = first_loud_ms(out, ot, vad_end, g["end_ms"] + 2000)
            row["end_of_speech_adc_ms"] = end_speech
            row["gate_audio"] = (first - end_speech) if (first and end_speech) else None
        row["guarded"] = [
            ev["verdict"]
            for ev in events
            if ev["name"] == "guard_verdict" and ev["request_id"] == rid
        ]
        row["tool_ack"] = any(ev["name"] == "tool_ack" and ev["request_id"] == rid for ev in events)
        turns.append(row)
    barge = [r for r in spans if r["name"] == "barge_in"]
    barge_rows = []
    for r in barge:
        row = {"span_ms": r["dur_ms"], "via": r.get("via")}
        if has_audio:
            last = playing_until_ms(out, ot, r["start_ms"], r["end_ms"] + 3000)
            row["audio_ms"] = (last - r["start_ms"]) if last else 0.0
        barge_rows.append(row)
    wer = stt_wer(meta)
    gate_key = "gate_audio" if has_audio else "gate_span"
    gates = [t[gate_key] for t in turns if t.get(gate_key) is not None]
    stage_summ = {s: _summ([t[s] for t in turns if t.get(s) is not None]) for s, _, _ in STAGES}
    extra_summ = {s: _summ([t[s] for t in turns if t.get(s) is not None]) for s in EXTRA_STAGES}
    return {"dir": str(d), "meta": meta, "turns": turns, "gate_key": gate_key,
            "gate": _summ(gates), "stages": stage_summ, "extra": extra_summ,
            "barge_in": barge_rows, "wer": wer}  # fmt: skip


def stt_wer(meta: dict[str, Any]) -> dict[str, Any] | None:
    """WER of the transcripts against the scripted prompts (wake word included in both)."""
    try:
        import jiwer
    except ImportError:
        return None
    from scripts.bench.metrics import normalize_for_wer

    refs = meta["prompts"]
    if "heard" in meta:  # each prompt with the transcript of the turn JARVIS answered
        pairs = [
            (refs[int(k) - 1], v)
            for k, v in sorted(meta["heard"].items(), key=lambda kv: int(kv[0]))
        ]
    else:  # older runs: in order
        heard = [t for who, t, _ in meta["transcripts"] if who == "you"]
        pairs = list(zip(refs, heard[: len(refs)], strict=False))
    if not pairs:
        return None
    r = [normalize_for_wer(a) for a, _ in pairs]
    h = [normalize_for_wer(b) for _, b in pairs]
    return {"wer": float(jiwer.wer(r, h)), "n": len(pairs),
            "pairs": [{"ref": a, "hyp": b} for a, b in pairs]}  # fmt: skip


def fmt(x: float | None) -> str:
    return "–" if x is None else f"{x:,.0f}"


def render(a: dict[str, Any], tag: str) -> str:
    m = a["meta"]
    g = a["gate"]
    lines = [f"# Voice latency: {tag} ({m['mode']})", "",
             f"- **Run:** `{a['dir']}` (audio and spans; not committed)",
             f"- **Mode:** {m['mode']}" + (f"; mic `{m.get('mic')}`, output `{m.get('speaker')}`" if m.get("mic") else ""),
             "- **Gate source:** " + ("audio clock (ADC end of speech → DAC first audio)" if a["gate_key"] == "gate_audio"
                                       else "span clock, simulated audio (software stages only; no hardware latency)"),
             ""]  # fmt: skip
    if m.get("missed_prompts") or m.get("missed_barge_ins"):
        lines[-1:-1] = [f"- **Missed:** prompts {m.get('missed_prompts') or 'none'} (no answer after two tries); "
                        f"barge-in trials {m.get('missed_barge_ins') or 'none'}"]  # fmt: skip
    if g:
        lines += [
            f"**Gate (800 ms): median {fmt(g['median'])} ms, p90 {fmt(g['p90'])} ms, max {fmt(g['max'])} ms, n = {g['n']:.0f}.**",
            "",
        ]
    lines += ["| Stage | Budget (ms) | Median | p90 | n |", "| --- | --- | --- | --- | --- |"]
    for name, budget, label in STAGES:
        s = a["stages"].get(name)
        lines.append(
            f"| {label} (`{name}`) | {budget} | {fmt(s and s['median'])} | {fmt(s and s['p90'])} | {fmt(s and s['n'])} |"
        )
    for name in EXTRA_STAGES:
        s = a["extra"].get(name)
        lines.append(
            f"| `{name}` (inside the above) | – | {fmt(s and s['median'])} | {fmt(s and s['p90'])} | {fmt(s and s['n'])} |"
        )
    lines += ["", "## Turns", "", "| # | Gate | eos | STT | first token | first piece | TTS | hold | playout | guard | ack |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    for i, t in enumerate(a["turns"], 1):
        lines.append(f"| {i} | {fmt(t.get(a['gate_key']))} | {fmt(t['eos'])} | {fmt(t['stt_final'])} | {fmt(t['llm_first_token'])} | "
                     f"{fmt(t['first_piece'])} | {fmt(t['tts_first_chunk'])} | {fmt(t['guard_hold'])} | {fmt(t['playout'])} | "
                     f"{', '.join(t['guarded']) or '–'} | {'yes' if t['tool_ack'] else ''} |")  # fmt: skip
    if a["barge_in"]:
        lines += [
            "",
            "## Barge-in (target 200 ms)",
            "",
            "| # | via | span (onset → stop call) | audio (onset → last output sample) |",
            "| --- | --- | --- | --- |",
        ]
        for i, b in enumerate(a["barge_in"], 1):
            lines.append(f"| {i} | {b['via']} | {fmt(b['span_ms'])} | {fmt(b.get('audio_ms'))} |")
    if a["wer"]:
        w = a["wer"]
        lines += ["", f"## STT on this mic: WER {w['wer']:.1%} over {w['n']} prompts", "",
                  "| Said | Heard |", "| --- | --- |"]  # fmt: skip
        lines += [f"| {p['ref']} | {p['hyp']} |" for p in w["pairs"]]
    lines += ["", "## Replies", ""]
    lines += [f"- **{who}:** {t}" for who, t, _ in m["transcripts"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    lv = sub.add_parser("live")
    lv.add_argument("--input")
    lv.add_argument("--output")
    lv.add_argument("--tag", default="live")
    lv.add_argument("--prompts", type=int, default=len(PROMPTS))
    lv.add_argument("--barge-in-trials", type=int, default=3)
    lv.add_argument("--allow-busy-gpu", action="store_true")
    st = sub.add_parser("selftest")
    st.add_argument("--prompts", type=int, default=len(PROMPTS))
    st.add_argument("--gap", type=float, default=9.0, help="seconds of silence after each prompt")
    st.add_argument("--allow-busy-gpu", action="store_true")
    rp = sub.add_parser("replay")
    rp.add_argument("run", type=Path)
    rp.add_argument("--gap", type=float, default=9.0)
    rp.add_argument("--allow-busy-gpu", action="store_true")
    rep = sub.add_parser("report")
    rep.add_argument("run", type=Path)
    rep.add_argument("--tag", default=None)
    rep.add_argument("--out", type=Path, default=None, help="default: <run_dir>/report.md")
    rep.add_argument("--force", action="store_true", help="overwrite an existing --out file")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]
    s = get_settings()
    if a.cmd == "report":
        res = analyze(a.run)
        tag = a.tag or a.run.name.split("-", 3)[-1]
        md = render(res, tag)
        (a.run / "analysis.json").write_text(
            json.dumps(res, indent=1, default=str), encoding="utf-8"
        )
        out = report_path(a.run, a.out, force=a.force)
        out.write_text(md, encoding="utf-8")
        print(md)
        print(out)
        return 0
    pre = preflight(a.allow_busy_gpu)
    if a.cmd == "live":
        out = run_dir(s, a.tag)
        (out / "preflight.json").write_text(json.dumps(pre), encoding="utf-8")
        asyncio.run(run_live(a, out))
    elif a.cmd == "selftest":
        prompts = PROMPTS[: a.prompts]
        out = run_dir(s, "selftest")
        asyncio.run(run_simulated(a, synth_clips(s, prompts), prompts, "selftest", out))
    else:
        meta = json.loads((a.run / "meta.json").read_text(encoding="utf-8"))
        clips = cut_clips(a.run, meta)
        out = run_dir(s, "replay")
        asyncio.run(run_simulated(a, clips, meta["prompts"][: len(clips)], "replay", out))
    res = analyze(out)
    print(render(res, out.name.split("-", 3)[-1]))
    return 0


def report_path(run: Path, out: Path | None, *, force: bool = False) -> Path:
    """Where `report` writes: the run's own folder by default (never the repo); an explicit
    --out path is never overwritten without --force (a dated name once replaced a written-up
    report)."""
    if out is None:
        return run / "report.md"
    if out.exists() and not force:
        raise SystemExit(f"{out} exists; pick another --out or pass --force")
    return out


def cut_clips(d: Path, meta: dict[str, Any]) -> list[np.ndarray]:
    """The user's utterances from a live run's mic recording (VAD start - 300 ms to the gate's
    end-of-speech + 200 ms), for a repeatable replay."""
    mic, mic_t, rate = load_track(d / "mic.wav")
    t = sample_times(mic_t, rate)
    recs = [json.loads(x) for x in (d / "spans.jsonl").read_text(encoding="utf-8").splitlines()]
    gates = [r for r in recs if r["kind"] == "span" and r["name"] == "gate"]
    stt = [r for r in recs if r["kind"] == "span" and r["name"] == "stt_final"]
    clips = []
    for g in gates:
        s = [x for x in stt if x["start_ms"] >= g["start_ms"]][:1]
        audio_ms = int(s[0].get("audio_ms", 3000)) if s else 3000
        sel = (t >= g["start_ms"] - audio_ms - 300) & (t <= g["start_ms"] + 200)
        clips.append(mic[sel])
    return clips


if __name__ == "__main__":
    sys.exit(main())

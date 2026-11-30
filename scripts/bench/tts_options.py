"""TTS options for the 150 ms first-chunk budget: Kokoro CPU/GPU, Piper CPU, phrase cache.

Each mode writes <data>/bench/tts-options/<name>.json; `report` turns them into markdown.
GPU Kokoro and Piper need their own venvs (onnxruntime-gpu and piper-tts conflict with the
project's onnxruntime), so the commands name the interpreter:

    uv run python -m scripts.bench.tts_options kokoro-cpu --threads 8
    D:\\jarvis-data\\venvs\\tts-gpu\\Scripts\\python -m scripts.bench.tts_options kokoro-gpu
    D:\\jarvis-data\\venvs\\piper\\Scripts\\python -m scripts.bench.tts_options piper
    uv run python -m scripts.bench.tts_options cache
    uv run python -m scripts.bench.tts_options report
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from scripts.bench.config import FAST_MODEL_ID, Paths, get_paths, load_config
from scripts.bench.metrics import median, spill_reasons, summarize
from scripts.bench.tts_bench import TTS_TEXTS, lead_text

# Distinct openings JARVIS might generate. Each is synthesized once, so every one is a new
# input length: what live replies look like (GPU kernels may re-tune per new shape).
VARIED = [
    "Good evening, sir.",
    "The forecast says rain after four.",
    "It's half past seven in Tokyo.",
    "I've paused the music.",
    "Your timer is set for ten minutes.",
    "Three new emails, sir, none urgent.",
    "The printer has finished the bracket.",
    "I'm afraid the lab is still cold.",
    "Shall I open the project notes?",
    "That will take about two hours.",
    "Rather a lot of traffic on the bridge.",
    "Done, sir.",
]
ACK_PHRASES = [
    "Right away, sir.",
    "One moment, sir.",
    "Of course, sir.",
    "Certainly, sir.",
    "On it, sir.",
    "Very good, sir.",
    "Checking now, sir.",
    "As you wish, sir.",
]
PIPER_VOICE = "en/en_GB/alan/medium/en_GB-alan-medium.onnx"
PIPER_VOICE_REV = "7d1912925c997866f80a3948d2122926c87a6058"
PIPER_VOICE_SHA256 = "0a309668932205e762801f1efc2736cd4b0120329622adf62be09e56339d3330"
FAST_MODEL = FAST_MODEL_ID  # D37
STT_MODEL = "small.en"  # D26


def out_dir(paths: Paths) -> Path:
    d = paths.bench / "tts-options"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save(paths: Paths, name: str, data: dict[str, Any]) -> Path:
    p = out_dir(paths) / f"{name}.json"
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"wrote {p}")
    return p


def _fixed_texts() -> dict[str, str]:
    texts = dict(TTS_TEXTS)
    for k in (2, 3, 4):
        texts[f"lead{k}"] = lead_text(TTS_TEXTS["reply"], k)
    return texts


def measure_first_chunk(first_chunk: Callable[[str], float], reps: int) -> dict[str, Any]:
    """Repeated fixed texts (warm shapes) plus one pass over VARIED (cold shapes)."""
    first_chunk("Warming up.")
    out: dict[str, Any] = {}
    for key, text in _fixed_texts().items():
        out[key] = {
            "text": text,
            "first_chunk_ms": summarize([first_chunk(text) for _ in range(reps)]),
        }
    varied = [first_chunk(t) for t in VARIED]
    out["varied"] = {"n": len(varied), "first_chunk_ms": summarize(varied), "each_ms": varied}
    return out


# --- Kokoro ---------------------------------------------------------------------------------


class KokoroRunner:
    """One session and one event loop for the whole run (no per-call setup)."""

    def __init__(self, providers: list[Any], threads: int | None) -> None:
        import onnxruntime as rt
        from kokoro_onnx import Kokoro

        cfg = load_config()
        from scripts.bench.download import fetch_tts

        files = fetch_tts(get_paths(), cfg)
        so = rt.SessionOptions()
        if threads:
            so.intra_op_num_threads = threads
        so.log_severity_level = 3
        self.sess = rt.InferenceSession(
            str(files["kokoro-fp32"]), sess_options=so, providers=providers
        )
        self.kokoro = Kokoro.from_session(self.sess, str(files["voices"]))
        self.voice = self.kokoro.voices[cfg.tts.voice]  # resolve the .npz entry once
        self.lang = cfg.tts.lang
        self.loop = asyncio.new_event_loop()

    def first_chunk_ms(self, text: str) -> float:
        async def go() -> float:
            t0 = time.perf_counter()
            stream = self.kokoro.create_stream(text, voice=self.voice, speed=1.0, lang=self.lang)
            async for _ in stream:
                ms = (time.perf_counter() - t0) * 1000
                await stream.aclose()
                return ms
            raise RuntimeError("no audio")

        return self.loop.run_until_complete(go())

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        samples, sr = self.kokoro.create(text, voice=self.voice, speed=1.0, lang=self.lang)
        return np.asarray(samples, dtype=np.float32), int(sr)


def kokoro_cpu(paths: Paths, threads: int | None, reps: int) -> None:
    r = KokoroRunner(["CPUExecutionProvider"], threads)
    data = {
        "option": "kokoro-cpu",
        "threads": threads or "default",
        **measure_first_chunk(r.first_chunk_ms, reps),
    }
    _save(paths, f"kokoro-cpu-t{threads or 'default'}", data)


def _voice_turn(url: str, tools: list[dict[str, Any]], i: int) -> Any:
    from scripts.bench.llm_bench import VOICE_SYSTEM, VOICE_TURNS, chat_stream

    msgs = [
        {"role": "system", "content": VOICE_SYSTEM},
        {"role": "user", "content": VOICE_TURNS[i % 5]},
    ]
    return chat_stream(url, msgs, tools=tools, max_tokens=48)


def _residents_round(
    url: str, tools: list[dict[str, Any]], whisper: Any, audios: list[Any], n: int
) -> dict[str, Any]:
    from scripts.bench.stt_bench import transcribe

    stt, ttft, clause = [], [], []
    for i in range(n):
        stt.append(transcribe(whisper, audios[i % len(audios)])[1])
        r = _voice_turn(url, tools, i)
        if r.ttft_ms is not None:
            ttft.append(r.ttft_ms)
        if r.first_clause_ms is not None:
            clause.append(r.first_clause_ms)
    return {
        "stt_final_ms": summarize(stt),
        "voice_ttft_ms": summarize(ttft),
        "voice_first_clause_ms": summarize(clause),
    }


def _gen_tps(url: str) -> float:
    from scripts.bench.llm_bench import chat

    r = chat(
        url,
        [{"role": "user", "content": "Describe a workshop in about 150 words."}],
        max_tokens=200,
    )
    return float(r["timings"]["predicted_per_second"])


def kokoro_gpu(paths: Paths, reps: int, algo: str) -> None:
    """Kokoro on CUDA with the D25/D26 residents loaded: VRAM, spill and contention checks."""
    import onnxruntime as rt

    rt.preload_dlls()  # cuDNN/cuBLAS from the nvidia-* wheels, before ctranslate2 loads its own

    from scripts.bench.audio import load_manifest, read_wav
    from scripts.bench.download import fetch_llm, fetch_stt
    from scripts.bench.llama_server import LlamaServer
    from scripts.bench.run import FAST_PORT
    from scripts.bench.sampler import MemorySampler, vram_used_mib
    from scripts.bench.stt_bench import add_cuda_dlls, load_whisper
    from scripts.bench.tools_eval import load_tools

    cfg = load_config()
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    add_cuda_dlls(bin_dir)
    fast = next(m for m in cfg.llms("fast") if m.id == FAST_MODEL)
    stt = next(s for s in cfg.stt if s.id == STT_MODEL)
    clips = [c.path(paths.stt_clips) for c in load_manifest() if c.tag == "desk-mic"]
    audios = [read_wav(p) for p in clips if p.exists()]
    tools = load_tools()
    data: dict[str, Any] = {
        "option": "kokoro-gpu",
        "cudnn_conv_algo_search": algo,
        "vram_idle_mib": vram_used_mib(),
    }
    log = out_dir(paths) / "kokoro-gpu-llama-server.log"

    with MemorySampler(vram_baseline_mib=data["vram_idle_mib"]) as smp:
        srv = LlamaServer(bin_dir, cfg.llama_cpp, fetch_llm(paths, fast), FAST_PORT, "gpu", log)
        with srv:
            smp.watch("llama-server", srv.pid)
            smp.watch("harness", os.getpid())
            whisper = load_whisper(fetch_stt(paths, stt), stt.compute_type)
            _residents_round(srv.url, tools, whisper, audios, 2)  # warm-up
            n = max(reps, len(audios))
            data["residents_only"] = _residents_round(srv.url, tools, whisper, audios, n)
            data["residents_only"]["gen_tps"] = median([_gen_tps(srv.url) for _ in range(3)])
            data["vram_residents_mib"] = vram_used_mib()

            r = KokoroRunner(
                [
                    ("CUDAExecutionProvider", {"cudnn_conv_algo_search": algo}),
                    "CPUExecutionProvider",
                ],
                None,
            )
            data["providers"] = r.sess.get_providers()
            data["tts_idle"] = measure_first_chunk(r.first_chunk_ms, reps)
            data["vram_with_kokoro_mib"] = vram_used_mib()

            data["with_kokoro"] = _residents_round(srv.url, tools, whisper, audios, n)
            data["with_kokoro"]["gen_tps"] = median([_gen_tps(srv.url) for _ in range(3)])

            # Contention: TTS while the LLM is still generating (the real voice-path overlap).
            busy: list[float] = []
            tps: list[float] = []
            for i in range(reps):
                th = threading.Thread(target=lambda: tps.append(_gen_tps(srv.url)))
                th.start()
                time.sleep(0.3)
                busy.append(r.first_chunk_ms(VARIED[i % len(VARIED)]))
                th.join()
            data["tts_during_llm_generation"] = {
                "first_chunk_ms": summarize(busy),
                "llm_gen_tps": summarize(tps),
            }
            del whisper

    data["memory"] = smp.stats.to_dict()
    base, wk = data["residents_only"], data["with_kokoro"]
    data["possible_spill"] = spill_reasons(
        vram_peak_mib=smp.stats.vram_peak_mib,
        vram_total_mib=smp.stats.vram_total_mib,
        ttft_ms=wk["voice_ttft_ms"]["median"],
        solo_ttft_ms=base["voice_ttft_ms"]["median"],
        stt_ms=wk["stt_final_ms"]["median"],
        solo_stt_ms=base["stt_final_ms"]["median"],
    )
    _save(paths, f"kokoro-gpu-{algo.lower()}", data)


# --- Piper ----------------------------------------------------------------------------------


# en_GB voices at PIPER_VOICE_REV: path and the LFS sha256 Hugging Face publishes for it.
PIPER_VOICES: dict[str, tuple[str, str]] = {
    "alan-medium": (PIPER_VOICE, PIPER_VOICE_SHA256),
    "alan-low": ("en/en_GB/alan/low/en_GB-alan-low.onnx",
                 "a1f60584620a2bed203de823d08f5abb336fb15f3d6f33f8c341e3e2cabf5dde"),
    "northern_english_male-medium": (
        "en/en_GB/northern_english_male/medium/en_GB-northern_english_male-medium.onnx",
        "41199d55776c142c151e018cf77bea80ca5f01b7b834f81cd781df5b751bf2fb"),
    "semaine-medium": ("en/en_GB/semaine/medium/en_GB-semaine-medium.onnx",
                       "d6dab6f3b92db43ea3f78c7f20dc8eadb47a1f15d8a1c9d451cf3ccd201a2f66"),
    "vctk-medium": ("en/en_GB/vctk/medium/en_GB-vctk-medium.onnx",
                    "fc3d92d266b1a6c03af2a38215e0eee430ca7fb360f641d7c3dcb17c7670c0f3"),
    "aru-medium": ("en/en_GB/aru/medium/en_GB-aru-medium.onnx",
                   "cbdeeec713222dc17fb8f52212b62b30b8ddbaa521a6781022ed86a4a136e5bc"),
    "cori-high": ("en/en_GB/cori/high/en_GB-cori-high.onnx",
                  "470b4dd634c98f8a4850d7626ffc3dfc90774628eeef6605a6dd8f88f30a5903"),
}  # fmt: skip


def piper_voice_path(paths: Paths, key: str) -> Path:
    """Download (pinned) and sha256-check one Piper voice and its config."""
    from huggingface_hub import hf_hub_download

    from scripts.bench.download import check_sha256

    rel, sha = PIPER_VOICES[key]
    root = paths.models / "piper"
    model = Path(hf_hub_download("rhasspy/piper-voices", rel, revision=PIPER_VOICE_REV,
                                 local_dir=root))  # fmt: skip
    hf_hub_download("rhasspy/piper-voices", rel + ".json", revision=PIPER_VOICE_REV, local_dir=root)
    check_sha256(model, sha)
    return model


def piper(
    paths: Paths, reps: int, voice_key: str = "alan-medium", speaker: str | None = None
) -> None:
    from piper import PiperVoice, SynthesisConfig  # pyright: ignore[reportMissingImports]

    model = piper_voice_path(paths, voice_key)
    t0 = time.perf_counter()
    voice = PiperVoice.load(str(model))
    load_s = time.perf_counter() - t0
    speakers: dict[str, int] = dict(voice.config.speaker_id_map)
    if speaker is not None and speaker not in speakers:
        raise SystemExit(f"{voice_key} has no speaker {speaker!r}; it has {sorted(speakers)}")
    syn = SynthesisConfig(speaker_id=speakers[speaker]) if speaker is not None else None

    def first_chunk_ms(text: str) -> float:
        t = time.perf_counter()
        for _chunk in voice.synthesize(text, syn_config=syn):
            return (time.perf_counter() - t) * 1000
        raise RuntimeError("no audio")

    default = voice_key == "alan-medium" and speaker is None
    tag = "piper" if default else f"piper-{voice_key}" + (f"-{speaker}" if speaker else "")
    data = {"option": "piper-cpu" if default else tag, "voice": Path(model).stem,
            "speaker": speaker, "sample_rate": voice.config.sample_rate, "load_s": load_s,
            **measure_first_chunk(first_chunk_ms, reps)}  # fmt: skip
    # Samples for a listening comparison (never committed: they live under JARVIS_DATA_DIR).
    import wave

    sample_dir = out_dir(paths) / "samples"
    sample_dir.mkdir(exist_ok=True)
    for name, text in (("ack", TTS_TEXTS["ack"]), ("reply", TTS_TEXTS["reply"])):
        with wave.open(str(sample_dir / f"{tag}-{name}.wav"), "wb") as w:
            voice.synthesize_wav(text, w, syn_config=syn)
    _save(paths, "piper-cpu" if default else tag, data)


def piper_speakers(paths: Paths, voice_key: str) -> None:
    from piper import PiperVoice  # pyright: ignore[reportMissingImports]

    voice = PiperVoice.load(str(piper_voice_path(paths, voice_key)))
    print(json.dumps(dict(voice.config.speaker_id_map), indent=1))


# --- Phrase cache ---------------------------------------------------------------------------


def cache(paths: Paths, reps: int) -> None:
    """Pre-synthesize the acknowledgment set once; time a lookup returning playable PCM16."""
    from scripts.bench.audio import write_wav

    r = KokoroRunner(["CPUExecutionProvider"], None)
    t0 = time.perf_counter()
    store: dict[str, bytes] = {}
    sample_dir = out_dir(paths) / "samples"
    for phrase in ACK_PHRASES:
        audio, sr = r.synth(phrase)
        store[phrase] = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
        slug = phrase.split(",")[0].lower().replace(" ", "-")
        write_wav(sample_dir / f"cache-{slug}.wav", audio, sr)
    build_s = time.perf_counter() - t0
    lookups: list[float] = []
    for i in range(reps * 10):
        t = time.perf_counter()
        pcm = store[ACK_PHRASES[i % len(ACK_PHRASES)]]
        _first = memoryview(pcm)[:4800]  # first 100 ms at 24 kHz, 16-bit
        lookups.append((time.perf_counter() - t) * 1000)
    data = {
        "option": "phrase-cache",
        "phrases": ACK_PHRASES,
        "build_s": build_s,
        "bytes": sum(len(v) for v in store.values()),
        "lookup_ms": summarize(lookups),
    }
    _save(paths, "phrase-cache", data)


# --- Report ---------------------------------------------------------------------------------

EOS_MS = 150.0
TRANSPORT_MS = 100.0
BUDGET_MS = 800.0


def e2e_generated(stt_ms: float, clause_ms: float, tts_ms: float) -> float:
    """Turn whose first audio is generated text: waits for the first clause, then TTS."""
    return EOS_MS + stt_ms + clause_ms + tts_ms + TRANSPORT_MS


def e2e_cached(stt_ms: float, first_token_ms: float, lookup_ms: float) -> float:
    """Turn that opens with a cached acknowledgment, played once the first token shows intent."""
    return EOS_MS + stt_ms + first_token_ms + lookup_ms + TRANSPORT_MS


def _load(paths: Paths) -> dict[str, dict[str, Any]]:
    files = sorted(out_dir(paths).glob("*.json"))
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in files}


def _m(d: Any, *keys: str) -> float | None:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return float(d) if isinstance(d, int | float) else None


def option_rows(res: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per TTS option with first-chunk numbers and generated-first end-to-end."""
    gpu = next((v for k, v in res.items() if k.startswith("kokoro-gpu")), None)
    base = (gpu or {}).get("residents_only", {})
    rows: list[dict[str, Any]] = []
    for name, d in res.items():
        if name == "phrase-cache":
            continue
        on_gpu = name.startswith("kokoro-gpu")
        tts = d.get("tts_idle", d)
        lane = d.get("with_kokoro", base) if on_gpu else base
        stt = _m(lane, "stt_final_ms", "median")
        clause = _m(lane, "voice_first_clause_ms", "median")
        varied = _m(tts, "varied", "first_chunk_ms", "median")
        busy = _m(d, "tts_during_llm_generation", "first_chunk_ms", "median")
        gen_tts = busy if on_gpu and busy is not None else varied
        row: dict[str, Any] = {
            "option": name,
            "ack_ms": _m(tts, "ack", "first_chunk_ms", "median"),
            "lead2_ms": _m(tts, "lead2", "first_chunk_ms", "median"),
            "varied_ms": varied,
            "varied_p90_ms": _m(tts, "varied", "first_chunk_ms", "p90"),
            "busy_ms": busy,
            "stt_ms": stt,
            "clause_ms": clause,
            "generated_e2e_ms": None,
            "fits": None,
        }
        if stt is not None and clause is not None and gen_tts is not None:
            row["generated_e2e_ms"] = e2e_generated(stt, clause, gen_tts)
            row["fits"] = row["generated_e2e_ms"] <= BUDGET_MS
        rows.append(row)
    return rows


def _f(x: float | None) -> str:
    return "–" if x is None else f"{x:.0f}"


def render_report(res: dict[str, dict[str, Any]]) -> str:
    f = _f
    lines = ["# TTS options for the 150 ms first-chunk budget", ""]
    lines += [
        "| Option | Short ack | Lead 2 words | **Varied new sentences** (median / p90) "
        "| During LLM generation | STT final | First clause | **Generated-first e2e** | ≤ 800 ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in option_rows(res):
        fits = "–" if r["fits"] is None else ("yes" if r["fits"] else "NO")
        lines.append(
            f"| {r['option']} | {f(r['ack_ms'])} | {f(r['lead2_ms'])} "
            f"| **{f(r['varied_ms'])}** / {f(r['varied_p90_ms'])} | {f(r['busy_ms'])} "
            f"| {f(r['stt_ms'])} | {f(r['clause_ms'])} | **{f(r['generated_e2e_ms'])}** | {fits} |"
        )
    lines += [
        "",
        f"All in ms. End-to-end = {EOS_MS:.0f} (end of speech, budget) + STT + first clause + TTS "
        f"+ {TRANSPORT_MS:.0f} (transport, budget). GPU Kokoro uses its first chunk measured while "
        "the LLM is still generating; the others use varied new sentences (each a new input "
        "length, as live replies are).",
        "",
    ]
    gpu_name, gpu = next(((k, v) for k, v in res.items() if k.startswith("kokoro-gpu")), ("", None))
    if gpu:
        mem = gpu.get("memory", {})
        b, w = gpu["residents_only"], gpu["with_kokoro"]
        gib = lambda x: (x or 0) / 1024  # noqa: E731
        busy_tps = gpu["tts_during_llm_generation"]["llm_gen_tps"]["median"]
        lines += [
            f"## Kokoro on the 2060 beside qwen3-4b + small.en ({gpu_name})",
            "",
            "| | Residents only | + Kokoro on GPU |",
            "| --- | --- | --- |",
            f"| VRAM in use, GB | {gib(gpu['vram_residents_mib']):.2f} "
            f"| {gib(gpu['vram_with_kokoro_mib']):.2f} (peak {gib(mem.get('vram_peak_mib')):.2f} "
            f"of {gib(mem.get('vram_total_mib')):.2f}) |",
            f"| STT final (median) | {f(b['stt_final_ms']['median'])} "
            f"| {f(w['stt_final_ms']['median'])} |",
            f"| LLM voice first token | {f(b['voice_ttft_ms']['median'])} "
            f"| {f(w['voice_ttft_ms']['median'])} |",
            f"| LLM first clause | {f(b['voice_first_clause_ms']['median'])} "
            f"| {f(w['voice_first_clause_ms']['median'])} |",
            f"| LLM generation t/s | {b['gen_tps']:.0f} "
            f"| {w['gen_tps']:.0f} (while TTS runs: {busy_tps:.0f}) |",
            "",
            "Spill check: "
            + ("; ".join(gpu["possible_spill"]) or "no warning (VRAM headroom kept; STT and first "
               "token within 1.5x of residents-only)")
            + ".",
            "",
        ]  # fmt: skip
    pc = res.get("phrase-cache")
    if pc and gpu:
        b = gpu["residents_only"]
        stt, ttft = b["stt_final_ms"]["median"], b["voice_ttft_ms"]["median"]
        cached = e2e_cached(stt, ttft, pc["lookup_ms"]["median"])
        lines += [
            "## Phrase cache",
            "",
            f"{len(pc['phrases'])} acknowledgments pre-synthesized in {pc['build_s']:.1f} s "
            f"({pc['bytes'] / 1024:.0f} KiB); lookup median {pc['lookup_ms']['median']:.4f} ms.",
            "",
            f"- Turns that open with a cached acknowledgment: **{cached:.0f} ms** end-to-end "
            f"({EOS_MS:.0f} + STT {stt:.0f} + first token {ttft:.0f} + lookup "
            f"+ {TRANSPORT_MS:.0f}).",
            "- Turns that must speak generated text first: the table above. The cache does not "
            "help them.",
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("mode", choices=["kokoro-cpu", "kokoro-gpu", "piper", "cache", "report"])
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--threads", type=int, default=None)
    ap.add_argument("--algo", default="HEURISTIC", help="cudnn_conv_algo_search for kokoro-gpu")
    ap.add_argument("--out", type=Path, default=None, help="report: markdown path")
    ap.add_argument(
        "--voice", default="northern_english_male-medium", help="piper: key in PIPER_VOICES (D34)"
    )
    ap.add_argument("--speaker", default=None, help="piper: speaker name in a multi-speaker voice")
    ap.add_argument("--list-speakers", action="store_true", help="piper: print the speaker map")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]
    paths = get_paths()
    if args.mode == "kokoro-cpu":
        kokoro_cpu(paths, args.threads, args.reps)
    elif args.mode == "kokoro-gpu":
        kokoro_gpu(paths, args.reps, args.algo)
    elif args.mode == "piper":
        if args.list_speakers:
            piper_speakers(paths, args.voice)
        else:
            piper(paths, args.reps, args.voice, args.speaker)
    elif args.mode == "cache":
        cache(paths, args.reps)
    else:
        md = render_report(_load(paths))
        if args.out:
            args.out.write_text(md + "\n", encoding="utf-8")
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

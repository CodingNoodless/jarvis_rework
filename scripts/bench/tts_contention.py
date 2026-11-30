"""TTS first-chunk latency while an LLM is generating (the real voice-path overlap).

Piper and GPU Kokoro need their own venvs (see tts_options.py):

    D:\\jarvis-data\\venvs\\piper\\Scripts\\python -m scripts.bench.tts_contention piper --llm fast
    D:\\jarvis-data\\venvs\\piper\\Scripts\\python -m scripts.bench.tts_contention piper --llm main
    ...  piper --llm main --main-threads 6        # cap the main model's CPU threads
    ...  piper --llm main --preempt               # abort main generation when the voice turn speaks
    D:\\jarvis-data\\venvs\\tts-gpu\\Scripts\\python -m scripts.bench.tts_contention kokoro-gpu-lead

Results: <data>/bench/tts-options/contention-*.json (rendered by `tts_options report`).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx

from scripts.bench.config import Paths, get_paths, load_config
from scripts.bench.metrics import summarize
from scripts.bench.tts_bench import TTS_TEXTS, lead_text
from scripts.bench.tts_options import (
    FAST_MODEL,
    PIPER_VOICE,
    PIPER_VOICE_REV,
    PIPER_VOICE_SHA256,
    VARIED,
    out_dir,
)

FAST_PORT = 8091
MAIN_PORT = 8092
MAIN_MODEL = "qwen3-30b-a3b-abliterated"  # D27
GEN_PROMPT = "Write a detailed, multi-paragraph history of the printing press."
SETTLE_S = 0.3  # let generation reach steady state before the voice turn needs TTS


class Generator:
    """Background streamed generation that can be aborted, like a preempted main-model job."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.client = httpx.Client(verify=False, trust_env=False, timeout=600)  # one per run
        self.started = threading.Event()
        self.stop = threading.Event()
        self.tokens = 0
        self.t_first: float | None = None
        self.t_last: float | None = None
        self.thread: threading.Thread | None = None

    def _run(self) -> None:
        body = {
            "messages": [{"role": "user", "content": GEN_PROMPT}],
            "stream": True,
            "max_tokens": 2048,
            "temperature": 0.7,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        with self.client.stream("POST", f"{self.url}/v1/chat/completions", json=body) as r:
            for line in r.iter_lines():
                if self.stop.is_set():
                    break  # closing the stream makes llama-server stop this slot
                if not line.startswith("data: ") or line.endswith("[DONE]"):
                    continue
                if '"content"' in line:
                    now = time.perf_counter()
                    if self.t_first is None:
                        self.t_first = now
                        self.started.set()
                    self.tokens += 1
                    self.t_last = now

    def start(self) -> None:
        self.started.clear()
        self.stop.clear()
        self.tokens, self.t_first, self.t_last = 0, None, None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        if not self.started.wait(timeout=120):
            raise RuntimeError("generation did not start")
        time.sleep(SETTLE_S)

    def finish(self) -> float | None:
        """Stop generation; return its tokens/s over the measured window."""
        self.stop.set()
        assert self.thread is not None
        self.thread.join(timeout=120)
        if self.t_first and self.t_last and self.t_last > self.t_first:
            return (self.tokens - 1) / (self.t_last - self.t_first)
        return None


@contextlib.contextmanager
def servers(paths: Paths, llm: str, main_threads: int | None) -> Iterator[dict[str, Any]]:
    """Resident fast model on the GPU; with llm == "main", the 30B (fit placement) beside it."""
    from scripts.bench.download import fetch_llm
    from scripts.bench.llama_server import LlamaServer

    cfg = load_config()
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    fast = next(m for m in cfg.llms("fast") if m.id == FAST_MODEL)
    logs = out_dir(paths)
    with LlamaServer(bin_dir, cfg.llama_cpp, fetch_llm(paths, fast), FAST_PORT, "gpu",
                     logs / "contention-fast.log") as fs:  # fmt: skip
        if llm == "fast":
            yield {"gen_url": fs.url, "pids": {"fast": fs.pid}}
            return
        main = next(m for m in cfg.llms("main") if m.id == MAIN_MODEL)
        extra = ("--threads", str(main_threads)) if main_threads else ()
        with LlamaServer(bin_dir, cfg.llama_cpp, fetch_llm(paths, main), MAIN_PORT, "fit",
                         logs / "contention-main.log", extra_args=extra) as ms:  # fmt: skip
            yield {"gen_url": ms.url, "pids": {"fast": fs.pid, "main": ms.pid}}


def measure(
    first_chunk: Callable[[str], float],
    gen_url: str,
    texts: list[str],
    preempt: bool,
) -> dict[str, Any]:
    idle = [first_chunk(t) for t in texts]
    busy: list[float] = []
    tps: list[float] = []
    for t in texts:
        g = Generator(gen_url)
        g.start()
        if preempt:
            # Live voice wins: the voice turn aborts the main job, then speaks. Timed from the
            # moment TTS is needed, so the abort's cost is included.
            t0 = time.perf_counter()
            rate = g.finish()
            busy.append((time.perf_counter() - t0) * 1000 + first_chunk(t))
        else:
            busy.append(first_chunk(t))
            rate = g.finish()
        if rate:
            tps.append(rate)
    return {
        "idle_first_chunk_ms": summarize(idle),
        "busy_first_chunk_ms": summarize(busy),
        "busy_each_ms": busy,
        "llm_gen_tps": summarize(tps) if tps else None,
    }


def _sampled(
    paths: Paths, llm: str, main_threads: int | None, body: Callable[[str], dict[str, Any]]
) -> dict[str, Any]:
    import psutil

    from scripts.bench.sampler import MemorySampler, vram_used_mib

    vm = psutil.virtual_memory()
    data: dict[str, Any] = {
        "llm": llm,
        "main_threads": main_threads or "default",
        "ram_available_before_mib": vm.available / 2**20,
        "vram_before_mib": vram_used_mib(),
    }
    with MemorySampler(vram_baseline_mib=data["vram_before_mib"]) as smp:
        smp.watch("harness", os.getpid())
        with servers(paths, llm, main_threads) as srv:
            for name, pid in srv["pids"].items():
                smp.watch(name, pid)
            data.update(body(srv["gen_url"]))
    data["memory"] = smp.stats.to_dict()
    total = psutil.virtual_memory().total / 2**20
    data["paging_affected"] = bool(smp.stats.ram_peak_used_mib > 0.95 * total)
    return data


def piper_busy(paths: Paths, llm: str, main_threads: int | None, preempt: bool) -> None:
    from huggingface_hub import hf_hub_download
    from piper import PiperVoice  # pyright: ignore[reportMissingImports]  # piper venv only

    from scripts.bench.download import check_sha256

    model = Path(
        hf_hub_download("rhasspy/piper-voices", PIPER_VOICE, revision=PIPER_VOICE_REV,
                        local_dir=paths.models / "piper")
    )  # fmt: skip
    check_sha256(model, PIPER_VOICE_SHA256)
    voice = PiperVoice.load(str(model))

    def first_chunk(text: str) -> float:
        t = time.perf_counter()
        for _ in voice.synthesize(text):
            return (time.perf_counter() - t) * 1000
        raise RuntimeError("no audio")

    first_chunk("Warming up.")
    texts = VARIED * 2
    data = _sampled(paths, llm, main_threads,
                    lambda url: measure(first_chunk, url, texts, preempt))  # fmt: skip
    data.update({"tts": "piper-cpu", "preempt": preempt})
    tag = f"{llm}" + (f"-t{main_threads}" if main_threads else "") + ("-preempt" if preempt else "")
    _save(paths, f"contention-piper-{tag}", data)


def kokoro_gpu_lead(paths: Paths, algo: str) -> None:
    import onnxruntime as rt

    rt.preload_dlls()
    from scripts.bench.tts_options import KokoroRunner

    r = KokoroRunner([("CUDAExecutionProvider", {"cudnn_conv_algo_search": algo}),
                      "CPUExecutionProvider"], None)  # fmt: skip
    r.first_chunk_ms("Warming up.")
    fixed = lead_text(TTS_TEXTS["reply"], 2)

    def body(url: str) -> dict[str, Any]:
        varied = [lead_text(t, 2) for t in VARIED] * 2
        return {
            "varied_2_word_leads": measure(r.first_chunk_ms, url, varied, preempt=False),
            "repeated_2_word_lead": measure(r.first_chunk_ms, url, [fixed] * 12, preempt=False),
        }

    data = _sampled(paths, "fast", None, body)
    data.update({"tts": "kokoro-gpu", "cudnn_conv_algo_search": algo, "fixed_lead": fixed})
    _save(paths, f"contention-kokoro-gpu-lead2-{algo.lower()}", data)


def _save(paths: Paths, name: str, data: dict[str, Any]) -> None:
    p = out_dir(paths) / f"{name}.json"
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"wrote {p}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument("mode", choices=["piper", "kokoro-gpu-lead"])
    ap.add_argument("--llm", choices=["fast", "main"], default="fast")
    ap.add_argument("--main-threads", type=int, default=None)
    ap.add_argument("--preempt", action="store_true")
    ap.add_argument("--algo", default="EXHAUSTIVE")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]
    paths = get_paths()
    if args.mode == "piper":
        piper_busy(paths, args.llm, args.main_threads, args.preempt)
    else:
        kokoro_gpu_lead(paths, args.algo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

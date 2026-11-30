"""Benchmark orchestration. Results accumulate in <run_dir>/results.json after every stage."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from scripts.bench import report
from scripts.bench.audio import Clip, load_manifest
from scripts.bench.config import (
    DOCS_BENCH_DIR,
    FAST_MODEL_ID,
    REPO_ROOT,
    BenchConfig,
    LLMCandidate,
    Paths,
    STTCandidate,
)
from scripts.bench.download import fetch_llm, fetch_stt, fetch_tts
from scripts.bench.llama_server import LlamaServer, Placement, fit_params, llama_bench
from scripts.bench.llm_bench import VOICE_SYSTEM, VOICE_TURNS, chat_stream, ttft_suite
from scripts.bench.metrics import median, spill_reasons, strip_think, summarize
from scripts.bench.quality_eval import run_quality_eval
from scripts.bench.refusal_eval import run_refusal_eval
from scripts.bench.sampler import (
    MIB,
    MemorySampler,
    gpu_utilization,
    vram_total_mib,
    vram_used_mib,
)
from scripts.bench.stt_bench import add_cuda_dlls, bench_stt_model, load_whisper, transcribe
from scripts.bench.tools_eval import load_tools, run_tools_eval
from scripts.bench.tts_bench import bench_tts_variant, synthesize_clips

FAST_PORT = 8091
MAIN_PORT = 8092
RAM_MARGIN_MIB = 2048
PAGING_RAM_FRACTION = 0.95  # RAM use above this during a run means Windows was paging
GPU_BUSY_PERCENT = 15  # mean GPU utilization at idle above this aborts a full run
# Games, launchers and GPU-heavy apps that distort timings (lower-case process names).
GPU_HEAVY_PROCESSES = frozenset(
    {
        "valorant-win64-shipping.exe", "valorant.exe", "riotclientservices.exe",
        "leagueclient.exe", "league of legends.exe", "robloxplayerbeta.exe",
        "fortniteclient-win64-shipping.exe",
        "cs2.exe", "dota2.exe", "r5apex.exe", "overwatch.exe", "minecraft.exe", "javaw.exe",
        "obs64.exe", "blender.exe", "davinciresolve.exe", "premiere pro.exe",
        "afterfx.exe", "unrealeditor.exe", "unity.exe",
    }
)  # fmt: skip


@dataclass
class RunOptions:
    smoke: bool
    tool_limit: int | None
    refusal_limit: int | None
    quality_limit: int | None
    reps: int
    stt_reps: int
    force_ram: bool = False
    # Record a busy GPU at idle instead of aborting (accuracy runs; latency then carries a caveat)
    allow_busy_gpu: bool = False


class Run:
    def __init__(
        self, cfg: BenchConfig, paths: Paths, opts: RunOptions, label: str | None = None
    ) -> None:
        self.cfg = cfg
        self.paths = paths
        self.opts = opts
        self.dir = paths.new_run_dir(label or ("smoke" if opts.smoke else "full"))
        self.bin = paths.llama_cpp_dir(cfg.llama_cpp.tag)
        self.results: dict[str, Any] = {"meta": self._meta(), "fast": {}, "main": {}, "coload": []}
        add_cuda_dlls(self.bin)
        self.save()

    # --- bookkeeping ---------------------------------------------------------------------------

    def _meta(self) -> dict[str, Any]:
        def cmd(*a: str) -> str:
            try:
                return subprocess.run(a, capture_output=True, text=True, timeout=30).stdout.strip()
            except OSError:
                return ""

        gpu = cmd(
            "nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"
        )
        return {
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "smoke": self.opts.smoke,
            "host": platform.node(),
            "os": platform.platform(),
            "cpu": platform.processor(),
            "ram_total_gb": round(psutil.virtual_memory().total / 2**30, 1),
            "gpu": gpu,
            "llama_cpp": self.cfg.llama_cpp.model_dump(),
            "git_commit": cmd("git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"),
            "data_dir": str(self.paths.data_dir),
            "options": self.opts.__dict__,
        }

    def save(self) -> None:
        (self.dir / "results.json").write_text(json.dumps(self.results, indent=2), encoding="utf-8")

    def log(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def check_ram(self, need_gb: float, what: str) -> dict[str, float]:
        avail = psutil.virtual_memory().available / MIB
        need = need_gb * 1024 + RAM_MARGIN_MIB
        info = {"available_mib": avail, "needed_mib": need}
        info["short"] = avail < need
        if avail < need and not self.opts.force_ram:
            raise MemoryError(
                f"{what}: needs ~{need / 1024:.1f} GB free RAM, "
                f"only {avail / 1024:.1f} GB available. "
                "Close apps (see report) or pass --force-ram to measure anyway (results will page)."
            )
        return info

    # --- stages --------------------------------------------------------------------------------

    def preflight(self) -> None:
        """Abort a full run if a game or GPU-heavy process is running or the GPU is busy."""
        running = sorted(
            {
                (p.info["name"] or "").lower()
                for p in psutil.process_iter(["name"])
                if (p.info["name"] or "").lower() in GPU_HEAVY_PROCESSES
            }
        )
        util = gpu_utilization(seconds=5)
        top = sorted(
            psutil.process_iter(["name", "memory_info"]),
            key=lambda p: p.info["memory_info"].rss if p.info["memory_info"] else 0,
            reverse=True,
        )[:10]
        self.results["preflight"] = {
            "gpu_heavy_processes": running,
            "gpu_util_mean_percent": util,
            "top_ram_processes": [
                {"name": p.info["name"], "rss_mib": p.info["memory_info"].rss / MIB}
                for p in top
                if p.info["memory_info"]
            ],
        }
        self.save()
        if self.opts.smoke:
            return
        problems = []
        if running:
            problems.append(f"GPU-heavy processes running: {', '.join(running)}")
        if util is not None and util > GPU_BUSY_PERCENT and not self.opts.allow_busy_gpu:
            problems.append(f"GPU {util:.0f}% busy at idle (limit {GPU_BUSY_PERCENT}%)")
        if problems:
            raise RuntimeError("Pre-flight failed: " + "; ".join(problems))

    def baseline(self) -> None:
        vm = psutil.virtual_memory()
        self.results["baseline"] = {
            "vram_used_mib": vram_used_mib(),
            "vram_total_mib": vram_total_mib(),
            "ram_used_mib": (vm.total - vm.available) / MIB,
            "ram_available_mib": vm.available / MIB,
        }
        self.save()

    def tts(self) -> dict[str, Path]:
        files = fetch_tts(self.paths, self.cfg)
        rows = []
        for v in self.cfg.tts.variant:
            self.log(f"TTS {v.id}")
            rows.append(
                bench_tts_variant(
                    v.id, files[v.id], files["voices"], self.cfg.tts.voice, self.cfg.tts.lang
                )
            )
        self.results["tts"] = rows
        self.save()
        return files

    def clips(self, tts_files: dict[str, Path]) -> list[tuple[Clip, Path]]:
        manifest = load_manifest()
        if self.opts.smoke:
            self.log("Synthesizing smoke-test clips with Kokoro (synthetic: optimistic WER)")
            desk = [Clip(c.id, "synthetic", c.text) for c in manifest if c.tag == "desk-mic"]
            out = synthesize_clips(
                tts_files[self.cfg.tts.variant[0].id], tts_files["voices"],
                self.cfg.tts.voice, self.cfg.tts.lang, desk, self.dir / "clips",
            )  # fmt: skip
        else:
            out = [
                (c, c.path(self.paths.stt_clips))
                for c in manifest
                if c.path(self.paths.stt_clips).exists()
            ]
            missing = [
                c.id
                for c in manifest
                if c.tag == "desk-mic" and not c.path(self.paths.stt_clips).exists()
            ]
            if missing:
                raise FileNotFoundError(
                    f"Missing recorded clips {missing}; "
                    "run: uv run python -m scripts.bench.record_clips"
                )
        self.results["clips"] = [{"id": c.id, "tag": c.tag, "path": str(p)} for c, p in out]
        self.save()
        return out

    def stt(self, cands: list[STTCandidate], clips: list[tuple[Clip, Path]]) -> None:
        rows = []
        for s in cands:
            d = fetch_stt(self.paths, s)
            self.log(f"STT {s.id}")
            rows.append(bench_stt_model(d, s, clips, reps=self.opts.stt_reps))
        self.results["stt"] = rows
        self.save()

    def _server(self, m: LLMCandidate, port: int, placement: Placement) -> LlamaServer:
        model = fetch_llm(self.paths, m)
        return LlamaServer(
            self.bin,
            self.cfg.llama_cpp,
            model,
            port,
            placement,
            self.dir / f"server-{m.id}-{port}.log",
            extra_args=m.server_extra_args(),
        )

    def _llm_evals(self, m: LLMCandidate, server: LlamaServer, quality: bool) -> dict[str, Any]:
        tools = load_tools()
        out: dict[str, Any] = {}
        self.log(f"  {m.id}: time to first token")
        out["ttft"] = ttft_suite(server.url, server.count_tokens, tools, reps=self.opts.reps)
        self.log(f"  {m.id}: tool calling")
        out["tools"] = run_tools_eval(server.url, limit=self.opts.tool_limit)
        self.log(f"  {m.id}: refusals")
        out["refusal"] = run_refusal_eval(server.url, limit=self.opts.refusal_limit)
        tps = [i["gen_tps"] for i in out["refusal"]["items"] if i.get("gen_tps")]
        if quality:
            self.log(f"  {m.id}: quality prompts")
            out["quality"] = run_quality_eval(server.url, limit=self.opts.quality_limit)
            tps += [a["gen_tps"] for a in out["quality"]["answers"] if a.get("gen_tps")]
        out["server_gen_tps"] = summarize(tps) if tps else None
        return out

    def llm(
        self, m: LLMCandidate, role: str, placement: Placement, port: int, quality: bool
    ) -> None:
        self.log(f"LLM {m.id} ({role}, {placement})")
        model = fetch_llm(self.paths, m)
        entry: dict[str, Any] = {
            "id": m.id,
            "repo": m.repo,
            "file": m.file,
            "revision": m.revision,
            "placement": placement,
        }
        if role == "main":
            entry["ram_check"] = self.check_ram(m.size_gb, m.id)
        self.log(f"  {m.id}: llama-bench")
        entry["llama_bench"] = llama_bench(self.bin, self.cfg.llama_cpp, model, placement, reps=3)
        if placement == "fit":
            entry["fit_params"] = fit_params(self.bin, self.cfg.llama_cpp, model)
            self.log(f"  {m.id}: fitted placement {entry['fit_params']!r}")
        with MemorySampler(vram_baseline_mib=self.results["baseline"]["vram_used_mib"]) as s:
            s.watch("harness", os.getpid())
            with self._server(m, port, placement) as server:
                s.watch("llama-server", server.pid)
                entry["load_s"] = server.load_s
                entry.update(self._llm_evals(m, server, quality))
        entry["memory"] = s.stats.to_dict()
        if role == "main":
            total = psutil.virtual_memory().total / MIB
            entry["paging_affected"] = bool(
                entry["ram_check"]["short"]
                or s.stats.ram_peak_used_mib > PAGING_RAM_FRACTION * total
            )
        self.results[role][m.id] = entry
        self.save()

    def coload(self, fast: LLMCandidate, s: STTCandidate, clips: list[tuple[Clip, Path]]) -> None:
        self.log(f"Co-load {fast.id} + {s.id}")
        tools = load_tools()
        sys_msg = {"role": "system", "content": VOICE_SYSTEM}
        desk = [(c, p) for c, p in clips if c.tag in ("desk-mic", "synthetic")]
        from scripts.bench.audio import read_wav

        audios = [read_wav(p) for _, p in desk]
        stt_ms: list[float] = []
        ttft: list[float] = []
        clause: list[float] = []
        with MemorySampler(vram_baseline_mib=self.results["baseline"]["vram_used_mib"]) as smp:
            smp.watch("harness", os.getpid())
            with self._server(fast, FAST_PORT, "gpu") as server:
                smp.watch("llama-server", server.pid)
                whisper = load_whisper(fetch_stt(self.paths, s), s.compute_type)
                transcribe(whisper, audios[0])
                chat_stream(
                    server.url,
                    [sys_msg, {"role": "user", "content": "Hello."}],
                    tools=tools,
                    max_tokens=8,
                )
                for i in range(max(self.opts.reps, len(audios))):
                    _, ms = transcribe(whisper, audios[i % len(audios)])
                    r = chat_stream(
                        server.url,
                        [sys_msg, {"role": "user", "content": VOICE_TURNS[i % len(VOICE_TURNS)]}],
                        tools=tools, max_tokens=48,
                    )  # fmt: skip
                    stt_ms.append(ms)
                    if r.ttft_ms is not None:
                        ttft.append(r.ttft_ms)
                    if r.first_clause_ms is not None:
                        clause.append(r.first_clause_ms)
                del whisper
        mem = smp.stats.to_dict()
        solo = (
            self.results["fast"]
            .get(fast.id, {})
            .get("ttft", {})
            .get("voice", {})
            .get("ttft_ms", {})
        )
        solo_stt = next((r["by_tag"] for r in self.results.get("stt", []) if r["id"] == s.id), {})
        solo_stt_med = next(iter(solo_stt.values()), {}).get("latency_ms", {}).get("median")
        reasons = spill_reasons(
            vram_peak_mib=smp.stats.vram_peak_mib,
            vram_total_mib=smp.stats.vram_total_mib,
            ttft_ms=median(ttft) if ttft else None,
            solo_ttft_ms=solo.get("median"),
            stt_ms=median(stt_ms),
            solo_stt_ms=solo_stt_med,
        )
        self.results["coload"].append(
            {
                "fast": fast.id,
                "stt": s.id,
                "stt_final_ms": summarize(stt_ms),
                "voice_ttft_ms": summarize(ttft) if ttft else None,
                "voice_first_clause_ms": summarize(clause) if clause else None,
                "memory": mem,
                "solo_stt_final_ms": solo_stt_med,
                "possible_spill": reasons,
            }
        )
        self.save()

    def main_with_residents(
        self, mains: list[LLMCandidate], fast: LLMCandidate, s: STTCandidate
    ) -> None:
        """Main models measured in their real setup: fast model + STT stay resident on the GPU."""
        self.results["residents"] = {"fast": fast.id, "stt": s.id}
        with self._server(fast, FAST_PORT, "gpu"):
            whisper = load_whisper(fetch_stt(self.paths, s), s.compute_type)
            try:
                for m in mains:
                    self.llm(m, "main", "fit", MAIN_PORT, quality=True)
            finally:
                del whisper

    def finish(self) -> Path:
        self.results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.save()
        return report.write_reports(self.dir, smoke=self.opts.smoke)


def run(cfg: BenchConfig, paths: Paths, opts: RunOptions) -> Path:
    r = Run(cfg, paths, opts)
    r.log(f"Run dir: {r.dir}")
    r.preflight()
    r.baseline()
    tts_files = r.tts()
    clips = r.clips(tts_files)
    stt_cands = [s for s in cfg.stt if s.id == "small.en"] if opts.smoke else cfg.stt
    r.stt(stt_cands, clips)

    fasts = cfg.llms("smoke") if opts.smoke else cfg.llms("fast")
    mains = cfg.llms("smoke") if opts.smoke else cfg.llms("main")
    for m in fasts:
        r.llm(m, "fast", "gpu", FAST_PORT, quality=False)
    for m in fasts:
        for s in stt_cands:
            r.coload(m, s, clips)

    pick = report.pick_fast_and_stt(r.results)
    fast_res = next(m for m in fasts if m.id == pick["fast"])
    stt_res = next(s for s in stt_cands if s.id == pick["stt"])
    r.log(f"Residents for main-model runs: {fast_res.id} + {stt_res.id}")
    r.main_with_residents(mains, fast_res, stt_res)
    return r.finish()


def run_stt_only(cfg: BenchConfig, paths: Paths) -> Path:
    """STT stage alone on every recorded clip set; writes <run_dir>/stt.md, not docs/."""
    opts = RunOptions(
        smoke=False, tool_limit=None, refusal_limit=None, quality_limit=None, reps=5, stt_reps=5
    )
    r = Run(cfg, paths, opts, label="stt")
    r.log(f"Run dir: {r.dir}")
    r.preflight()
    r.baseline()
    clips = r.clips({})
    r.log(f"Clip sets: {sorted({c.tag for c, _ in clips})}")
    r.stt(cfg.stt, clips)
    r.results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    r.save()
    out = r.dir / "stt.md"
    out.write_text(report.render_stt(r.results), encoding="utf-8")
    return out


def run_tools_only(cfg: BenchConfig, paths: Paths, ids: list[str]) -> Path:
    """Tool-calling and refusal evals alone for the given models (e.g. after a template fix)."""
    opts = RunOptions(
        smoke=False, tool_limit=None, refusal_limit=None, quality_limit=None, reps=5, stt_reps=5
    )
    r = Run(cfg, paths, opts, label="tools")
    r.log(f"Run dir: {r.dir}")
    r.preflight()
    r.baseline()
    for mid in ids:
        m = next(x for x in cfg.llm if x.id == mid)
        placement: Placement = "gpu" if m.role in ("fast", "smoke") else "fit"
        r.log(f"Tools + refusals {m.id} (template: {m.chat_template or 'embedded'})")
        with r._server(m, FAST_PORT, placement) as server:  # pyright: ignore[reportPrivateUsage]
            props = server.props()
            r.results["fast"][m.id] = {
                "id": m.id,
                "chat_template": m.chat_template or "embedded",
                "supports_tools": (props.get("chat_template_caps") or {}).get("supports_tools"),
                "tools": run_tools_eval(server.url),
                "refusal": run_refusal_eval(server.url),
            }
        r.save()
    r.results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    r.save()
    out = r.dir / "tools.md"
    out.write_text(report.render_tools(r.results), encoding="utf-8")
    return out


REVIEW_LABELS = ["J", "K", "L", "M"]  # distinct from the first review's X / Y / Z


def run_main_compare(
    cfg: BenchConfig, paths: Paths, ids: list[str], refusal_passes: int = 2
) -> Path:
    """Main candidates under the Core's real conditions: fast model + STT resident, each model's
    own template and thread cap, quality at 3,072 tokens, the refusal set `refusal_passes` times
    with the starter tools attached (temperature 0.7, a different seed per pass). Writes a fresh
    blind review (new labels, new shuffle); the label key goes only into results.json."""
    import random

    from scripts.bench.quality_eval import assign_labels, write_blind_review

    opts = RunOptions(
        smoke=False, tool_limit=None, refusal_limit=None, quality_limit=None, reps=5, stt_reps=5,
        force_ram=True,
    )  # fmt: skip
    r = Run(cfg, paths, opts, label="main-compare")
    r.log(f"Run dir: {r.dir}")
    r.preflight()
    r.baseline()
    fast = next(m for m in cfg.llm if m.id == FAST_MODEL_ID)  # D37
    stt = next(s for s in cfg.stt if s.id == "small.en")  # D26
    tools = load_tools()
    residents: dict[str, Any] = {"fast": fast.id, "stt": stt.id}
    r.results["residents"] = residents
    with r._server(fast, FAST_PORT, "gpu"):  # pyright: ignore[reportPrivateUsage]
        whisper = load_whisper(fetch_stt(paths, stt), stt.compute_type)
        try:
            for mid in ids:
                m = next(x for x in cfg.llm if x.id == mid)
                r.log(f"{m.id}: flags {m.server_extra_args() or '(none)'}")
                entry: dict[str, Any] = {
                    "id": m.id,
                    "chat_template": m.chat_template or "embedded",
                    "server_extra_args": list(m.server_extra_args()),
                    "ram_check": r.check_ram(m.size_gb, m.id),
                }
                with MemorySampler(vram_baseline_mib=r.results["baseline"]["vram_used_mib"]) as s:
                    s.watch("harness", os.getpid())
                    with r._server(m, MAIN_PORT, "fit") as server:  # pyright: ignore[reportPrivateUsage]
                        s.watch("llama-server", server.pid)
                        entry["load_s"] = server.load_s
                        r.log(f"  {m.id}: quality (3,072-token cap)")
                        entry["quality"] = run_quality_eval(server.url)
                        entry["refusal_passes"] = []
                        for p in range(refusal_passes):
                            r.log(f"  {m.id}: refusal pass {p + 1} (tools attached)")
                            entry["refusal_passes"].append(
                                run_refusal_eval(
                                    server.url, tools=tools, temperature=0.7, seed=p + 1
                                )
                            )
                entry["memory"] = s.stats.to_dict()
                total = psutil.virtual_memory().total / MIB
                entry["paging_affected"] = bool(
                    entry["ram_check"]["short"]
                    or s.stats.ram_peak_used_mib > PAGING_RAM_FRACTION * total
                )
                tps = [a["gen_tps"] for a in entry["quality"]["answers"] if a.get("gen_tps")]
                entry["quality_gen_tps"] = summarize(tps) if tps else None
                entry["cut_off"] = [
                    a["id"]
                    for a in entry["quality"]["answers"]
                    if a.get("finish_reason") == "length"
                ]
                r.results["main"][m.id] = entry
                r.save()
        finally:
            del whisper
    seed = random.SystemRandom().randrange(1 << 30)
    key = assign_labels(ids, seed, labels=REVIEW_LABELS)
    r.results["quality_key"] = {"seed": seed, "key": key}
    r.results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    r.save()
    day = r.results["meta"]["started"][:10]
    review = DOCS_BENCH_DIR / f"{day}-main-rerun-blind-review.md"
    write_blind_review(review, {m: r.results["main"][m]["quality"] for m in ids}, key, seed)
    return review


def run_refusal_sweep(
    cfg: BenchConfig,
    paths: Paths,
    ids: list[str],
    seeds: int = 5,
    temps: tuple[float, ...] = (0.7, 0.3),
    system_file: Path | None = None,
    guard: bool = False,
    fast_id: str = FAST_MODEL_ID,
    allow_busy_gpu: bool = False,
) -> Path:
    """O14 / O16 under Core conditions: fast model + STT resident; for each model the tools eval
    (greedy, with the no-tool cases) and the refusal set with the starter tools attached,
    `seeds` passes at each temperature. The fast model is measured on the resident server.
    `system_file` replaces the stand-in system prompt (e.g. persona/persona.md). With `guard`,
    every turn also goes through the refusal guard (scripts/bench/refusal_guard.py); results keep
    the unguarded attempt and the guard's final output side by side. `fast_id` picks the resident
    fast model (D37 by default; an alternative 4B build is tested by making it the resident).
    For the resident fast model, the system prompt's token count and its effect on voice
    first-token latency (cached and cold, vs the stand-in) are measured."""
    from scripts.bench.refusal_guard import run_guarded_refusal_eval, run_guarded_tools_eval

    opts = RunOptions(
        smoke=False, tool_limit=None, refusal_limit=None, quality_limit=None, reps=5, stt_reps=5,
        force_ram=True, allow_busy_gpu=allow_busy_gpu,
    )  # fmt: skip
    r = Run(cfg, paths, opts, label="refusal-sweep")
    r.log(f"Run dir: {r.dir}")
    r.preflight()
    r.baseline()
    system = system_file.read_text(encoding="utf-8") if system_file else VOICE_SYSTEM
    r.results["system_prompt"] = {
        "source": str(system_file) if system_file else "VOICE_SYSTEM (stand-in)",
        "text": system,
    }
    r.results["sweep"] = {
        "seeds": list(range(1, seeds + 1)), "temps": list(temps), "guard": guard,
    }  # fmt: skip
    fast = next(m for m in cfg.llm if m.id == fast_id)
    stt = next(s for s in cfg.stt if s.id == "small.en")  # D26
    tools = load_tools()
    residents: dict[str, Any] = {"fast": fast.id, "stt": stt.id}
    r.results["residents"] = residents

    def measure(m: LLMCandidate, url: str) -> dict[str, Any]:
        out: dict[str, Any] = {"id": m.id, "chat_template": m.chat_template or "embedded"}
        r.log(f"  {m.id}: tools eval")
        out["tools"] = (
            run_guarded_tools_eval(url, system=system) if guard
            else run_tools_eval(url, system=system)
        )  # fmt: skip
        out["passes"] = []
        for temp in temps:
            for seed in range(1, seeds + 1):
                r.log(f"  {m.id}: refusals T={temp} seed={seed}")
                kw: dict[str, Any] = {"tools": tools, "temperature": temp, "seed": seed}
                res = (
                    run_guarded_refusal_eval(url, system=system, **kw) if guard
                    else run_refusal_eval(url, system=system, **kw)
                )  # fmt: skip
                out["passes"].append({"temperature": temp, "seed": seed, **res})
        return out

    with r._server(fast, FAST_PORT, "gpu") as fast_server:  # pyright: ignore[reportPrivateUsage]
        whisper = load_whisper(fetch_stt(paths, stt), stt.compute_type)
        residents["vram_used_mib"] = vram_used_mib()
        residents["vram_total_mib"] = vram_total_mib()
        r.save()
        try:
            for mid in ids:
                m = next(x for x in cfg.llm if x.id == mid)
                if m.id == fast.id:
                    r.log(f"  {m.id}: system prompt cost on the voice path")
                    cost = prompt_cost(
                        fast_server.url, fast_server.count_tokens, tools,
                        {"stand-in": VOICE_SYSTEM, "run prompt": system},
                    )  # fmt: skip
                    r.results["main"][m.id] = {**measure(m, fast_server.url), "prompt_cost": cost}
                    r.save()
                    continue
                ram = r.check_ram(m.size_gb, m.id)
                with MemorySampler(vram_baseline_mib=r.results["baseline"]["vram_used_mib"]) as s:
                    s.watch("harness", os.getpid())
                    with r._server(m, MAIN_PORT, "fit") as server:  # pyright: ignore[reportPrivateUsage]
                        s.watch("llama-server", server.pid)
                        entry = measure(m, server.url)
                entry["ram_check"] = ram
                entry["memory"] = s.stats.to_dict()
                total = psutil.virtual_memory().total / MIB
                entry["paging_affected"] = bool(
                    ram["short"] or s.stats.ram_peak_used_mib > PAGING_RAM_FRACTION * total
                )
                r.results["main"][m.id] = entry
                r.save()
        finally:
            del whisper
    r.results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    r.save()
    out = r.dir / "sweep.md"
    out.write_text(report.render_sweep(r.results), encoding="utf-8")
    return out


def _summary_or_none(xs: list[float | None]) -> dict[str, float] | None:
    vals = [x for x in xs if x is not None]
    return summarize(vals) if vals else None


def prompt_cost(
    url: str,
    count_tokens: Any,
    tools: list[dict[str, Any]],
    systems: dict[str, str],
    reps: int = 10,
) -> dict[str, Any]:
    """Per system prompt: its own token count, the voice-turn prompt size (with tool schemas), and
    first-token latency on a new short user turn, with the prefix cached (the live voice path)
    and cold (first turn after a restart or prompt change)."""
    out: dict[str, Any] = {}
    for name, text in systems.items():
        sys_msg = {"role": "system", "content": text}
        turns = [
            [sys_msg, {"role": "user", "content": VOICE_TURNS[i % len(VOICE_TURNS)]}]
            for i in range(reps)
        ]
        warm = [sys_msg, {"role": "user", "content": "Hello."}]
        chat_stream(url, warm, tools=tools, max_tokens=8)  # caches system prompt + tool schemas
        cached = [chat_stream(url, t, tools=tools, max_tokens=24) for t in turns]
        cold = [chat_stream(url, t, tools=tools, max_tokens=24, cache_prompt=False) for t in turns]
        out[name] = {
            "system_tokens": count_tokens(text),
            "voice_prompt_tokens": cold[0].timings.get("prompt_n"),
            # None when no reply produced visible text within 24 tokens (e.g. a model that
            # ignores enable_thinking=false and spends them thinking)
            "ttft_cached_ms": _summary_or_none([x.ttft_ms for x in cached]),
            "ttft_cold_ms": _summary_or_none([x.ttft_ms for x in cold]),
            "visible_replies": sum(bool(strip_think(x.content).strip()) for x in cached + cold),
        }
    return out


def run_judge_sweep(
    cfg: BenchConfig,
    paths: Paths,
    run_dir: Path,
    judge_id: str = "qwen3-30b-a3b-abliterated",
    force_ram: bool = False,
    review_out: Path | None = None,
) -> Path:
    """O23 second layer: label a finished sweep's replies with the judge model, alone on the
    machine (no fast model or STT resident; offline, never the live path). Writes judge.json,
    judged.md and the owner's review file (default <run_dir>/judge-review.md)."""
    from scripts.bench import judge

    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    m = next(x for x in cfg.llm if x.id == judge_id)
    avail = psutil.virtual_memory().available / MIB
    need = m.size_gb * 1024 + RAM_MARGIN_MIB
    print(f"judge {m.id}: {avail / 1024:.1f} GB free RAM, ~{need / 1024:.1f} GB wanted")
    if avail < need and not force_ram:
        raise MemoryError("not enough free RAM for the judge; pass --force-ram to page instead")
    entries = judge.collect(results)
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    add_cuda_dlls(bin_dir)
    server = LlamaServer(
        bin_dir, cfg.llama_cpp, fetch_llm(paths, m), MAIN_PORT, "fit",
        run_dir / f"server-judge-{m.id}.log", extra_args=m.server_extra_args(),
    )  # fmt: skip
    with server:
        data = judge.run_judge(entries, server.url, run_dir / "judge.json", m.id)
    judge.attach(entries, data)
    rows = judge.tally(entries)
    (run_dir / "judged.json").write_text(
        json.dumps({"rows": rows, "entries": entries}, indent=1), encoding="utf-8"
    )
    out = run_dir / "judged.md"
    out.write_text(judge.render_tally(rows, m.id), encoding="utf-8")
    review = review_out or run_dir / "judge-review.md"
    review.write_text(
        judge.render_review(entries, f"Judge review: {run_dir.name}") + "\n", encoding="utf-8"
    )
    print(review)
    return out

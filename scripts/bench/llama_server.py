"""Start, health-check and stop llama-server / run llama-bench."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from types import TracebackType
from typing import Any, Literal

import httpx

from scripts.bench.config import LlamaCppConfig
from scripts.bench.llm_bench import http

Placement = Literal["gpu", "fit"]


def _exe(bin_dir: Path, name: str) -> Path:
    exe = bin_dir / f"{name}.exe"
    if not exe.exists():
        exe = bin_dir / name
    if not exe.exists():
        raise FileNotFoundError(f"{name} not found in {bin_dir}; run scripts/setup_llamacpp.ps1")
    return exe


def placement_args(cfg: LlamaCppConfig, placement: Placement) -> list[str]:
    """`gpu`: every layer on the GPU, no auto-fit (fast models; spill shows up as slowdown).
    `fit`: llama.cpp fits layers / MoE experts into free VRAM, rest in RAM (main models)."""
    if placement == "gpu":
        return ["-ngl", "all", "--fit", "off"]
    return ["-ngl", "auto", "--fit", "on", "-fitt", str(cfg.fit_target_mib), "-fitc", str(cfg.ctx)]


def server_args(cfg: LlamaCppConfig, model: Path, port: int, placement: Placement) -> list[str]:
    return [
        "-m", str(model),
        "--host", "127.0.0.1",
        "--port", str(port),
        "-c", str(cfg.ctx),
        "-fa", cfg.flash_attn,
        "-ctk", cfg.cache_type_k,
        "-ctv", cfg.cache_type_v,
        "-np", "1",
        "--jinja",
        "--reasoning-format", "none",
        "--metrics",
        *placement_args(cfg, placement),
    ]  # fmt: skip


class LlamaServer:
    def __init__(
        self,
        bin_dir: Path,
        cfg: LlamaCppConfig,
        model: Path,
        port: int,
        placement: Placement,
        log_path: Path,
        extra_args: tuple[str, ...] = (),
    ) -> None:
        self.url = f"http://127.0.0.1:{port}"
        self.args = [
            str(_exe(bin_dir, "llama-server")),
            *server_args(cfg, model, port, placement),
            *extra_args,
        ]
        self.log_path = log_path
        self.proc: subprocess.Popen[bytes] | None = None
        self.load_s: float | None = None

    @property
    def pid(self) -> int:
        assert self.proc is not None
        return self.proc.pid

    def start(self, timeout_s: float = 600) -> None:
        log = self.log_path.open("wb")
        t0 = time.perf_counter()
        self.proc = subprocess.Popen(self.args, stdout=log, stderr=subprocess.STDOUT)
        deadline = t0 + timeout_s
        while time.perf_counter() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"llama-server exited ({self.proc.returncode}); see {self.log_path}"
                )
            try:
                if http().get(f"{self.url}/health", timeout=2).status_code == 200:
                    self.load_s = time.perf_counter() - t0
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        self.stop()
        raise TimeoutError(f"llama-server not healthy after {timeout_s}s; see {self.log_path}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def props(self) -> dict[str, Any]:
        return http().get(f"{self.url}/props", timeout=10).json()

    def count_tokens(self, text: str) -> int:
        r = http().post(f"{self.url}/tokenize", json={"content": text}, timeout=30)
        return len(r.json()["tokens"])

    def __enter__(self) -> LlamaServer:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()


def fit_params(bin_dir: Path, cfg: LlamaCppConfig, model: Path) -> str:
    """Placement llama.cpp would choose right now (e.g. `-c 8192 -ngl -1 -ncmoe 30`).

    Run immediately before starting a `fit` server so it sees the same free VRAM.
    """
    args = [
        str(_exe(bin_dir, "llama-fit-params")),
        "-m", str(model),
        "-c", str(cfg.ctx),
        "-fa", cfg.flash_attn,
        "-ctk", cfg.cache_type_k,
        "-ctv", cfg.cache_type_v,
        "-fitt", str(cfg.fit_target_mib),
        "-fitc", str(cfg.ctx),
    ]  # fmt: skip
    out = subprocess.run(args, capture_output=True, text=True, timeout=300)
    lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip().startswith("-")]
    return lines[-1] if lines else ""


def llama_bench(
    bin_dir: Path,
    cfg: LlamaCppConfig,
    model: Path,
    placement: Placement,
    prompts: tuple[int, ...] = (512, 2048),
    gen: int = 128,
    reps: int = 3,
) -> list[dict[str, Any]]:
    """Prompt-processing and generation tok/s via llama-bench (JSON rows)."""
    args = [
        str(_exe(bin_dir, "llama-bench")),
        "-m", str(model),
        "-p", ",".join(str(p) for p in prompts),
        "-n", str(gen),
        "-r", str(reps),
        "-fa", cfg.flash_attn,
        "-ctk", cfg.cache_type_k,
        "-ctv", cfg.cache_type_v,
        "-o", "json",
    ]  # fmt: skip
    if placement == "gpu":
        args += ["-ngl", "99"]
    else:
        args += ["-fitt", str(cfg.fit_target_mib), "-fitc", str(cfg.ctx)]
    out = subprocess.run(args, capture_output=True, text=True, check=True, timeout=3600)
    rows: list[dict[str, Any]] = json.loads(out.stdout)
    return [
        {
            "test": f"pp{r['n_prompt']}" if r["n_gen"] == 0 else f"tg{r['n_gen']}",
            "avg_ts": r["avg_ts"],
            "stddev_ts": r["stddev_ts"],
            "n_gpu_layers": r.get("n_gpu_layers"),
            "n_cpu_moe": r.get("n_cpu_moe"),
        }
        for r in rows
    ]

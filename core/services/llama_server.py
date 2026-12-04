"""The fast model's llama-server, started and health-checked by the Core.

Same flags as the benchmarks that measured it (D25/D37/D54): all layers on the GPU, no
auto-fit (a spill shows up as a slowdown), q8_0 KV cache, flash attention, one slot, Jinja
chat template, reasoning tags passed through. If a healthy server already answers on the
configured URL, it is reused and left running on exit. Windows service wrapping comes later
(D19).
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import TracebackType
from urllib.parse import urlparse

import httpx

from core.config import Settings
from core.telemetry import now_ms


def server_args(s: Settings) -> list[str]:
    url = urlparse(s.llm_fast_url)
    exe = s.data_dir / "bin" / "llama.cpp" / s.llama_cpp_tag / "llama-server.exe"
    if not exe.exists():
        exe = exe.with_suffix("")
    return [
        str(exe),
        "-m", str(s.data_path(s.fast_model)),
        "--host", url.hostname or "127.0.0.1",
        "--port", str(url.port or 8081),
        "-c", str(s.fast_ctx),
        "-fa", "on",
        "-ctk", "q8_0",
        "-ctv", "q8_0",
        "-np", "1",
        "--jinja",
        "--reasoning-format", "none",
        "--metrics",
        "-ngl", "all",
        "--fit", "off",
    ]  # fmt: skip


class FastModelServer:
    def __init__(self, settings: Settings, log_path: Path | None = None) -> None:
        self.settings = settings
        self.root = settings.llm_fast_url.rstrip("/").removesuffix("/v1")
        self.log_path = log_path or settings.data_dir / "logs" / "llama-fast.log"
        self.proc: subprocess.Popen[bytes] | None = None
        self.load_ms: float | None = None

    async def healthy(self, client: httpx.AsyncClient) -> bool:
        try:
            return (await client.get(f"{self.root}/health", timeout=2.0)).status_code == 200
        except httpx.HTTPError:
            return False

    async def start(self, timeout_s: float = 300.0) -> None:
        async with httpx.AsyncClient() as client:
            if await self.healthy(client):
                return  # someone else's server: reuse, don't own
            t0 = now_ms()
            proc = self.proc = await asyncio.to_thread(self._spawn)
            while now_ms() - t0 < timeout_s * 1000:
                if proc.poll() is not None:
                    raise RuntimeError(
                        f"llama-server exited ({proc.returncode}); see {self.log_path}"
                    )
                if await self.healthy(client):
                    self.load_ms = now_ms() - t0
                    return
                await asyncio.sleep(0.25)
        self.stop()
        raise TimeoutError(f"llama-server not healthy after {timeout_s}s; see {self.log_path}")

    def _spawn(self) -> subprocess.Popen[bytes]:
        args = server_args(self.settings)
        if not Path(args[0]).exists():
            raise FileNotFoundError(f"llama-server not found: {args[0]}")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("ab") as log:
            return subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    async def __aenter__(self) -> FastModelServer:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

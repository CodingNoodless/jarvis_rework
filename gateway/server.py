"""Run the gateway inside the voice process's event loop (D66), so the phone shares the one
Orchestrator, conversation and transcript log with the desk."""

from __future__ import annotations

import asyncio
from typing import Any

from core.interfaces.audio import AudioSink
from voice.loop import strip_wake


class CoreBrain:
    """A phone session's view of the Core: the shared STT and Orchestrator."""

    def __init__(self, stt: Any, orch: Any, max_tier: int = 1) -> None:
        self.stt = stt
        self.orch = orch
        self.max_tier = max_tier

    def prime(self) -> None:
        """Wake the GPU while the phone's button is held, so the final decode is fast."""
        prime = getattr(self.stt, "prime", None)
        if prime is not None:
            prime()

    async def transcribe(self, pcm16k: bytes) -> str:
        tr = await self.stt.transcribe(pcm16k, 16000)
        return strip_wake(tr.text)

    async def turn(self, text: str, sink: AudioSink) -> Any:
        return await self.orch.run_turn(text, sink=sink, device="phone", max_tier=self.max_tier)


class GatewayServer:
    def __init__(self, app: Any, host: str, port: int) -> None:
        import uvicorn

        cfg = uvicorn.Config(app, host=host, port=port, log_level="warning", lifespan="off",
                             ws_max_size=4 * 1024 * 1024)  # fmt: skip
        self.server = uvicorn.Server(cfg)
        self.server.install_signal_handlers = lambda: None  # type: ignore[method-assign]  # the voice loop owns Ctrl+C
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.task = asyncio.create_task(self.server.serve())
        for _ in range(100):
            if self.server.started or self.task.done():
                break
            await asyncio.sleep(0.05)
        if self.task.done():
            self.task.result()  # raise the bind error, if any

    async def stop(self) -> None:
        self.server.should_exit = True
        if self.task is not None:
            await asyncio.wait({self.task}, timeout=5)

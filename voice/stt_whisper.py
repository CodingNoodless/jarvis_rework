"""faster-whisper small.en (int8_float16 on the GPU, D26) behind the STT interface.

Decoding runs on worker threads, so the event loop never waits on the GPU. The model is
loaded with two workers: an in-flight partial never queues the final, which starts the moment
the utterance ends (the budget gives the final 150 ms; D26 measured 144 ms).

`prime()` (called at speech start) runs a tiny decode so the GPU clocks are up when the
utterance ends: after 5 s or more of GPU idle the first decode took 320-420 ms instead of
~125 ms; primed at speech start it took 132-135 ms (session 2026-12-02-01).

Partials re-decode the growing buffer every `partial_every_ms` (for logs and, later, the HUD).
They are off by default until the live benchmark shows they cost the final nothing.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from core.interfaces.types import AudioFrame, Transcript
from core.telemetry import now_ms

_dll_handles: list[Any] = []


def add_cuda_dlls(llama_bin: Path) -> None:
    """ctranslate2 bundles cuDNN but needs cuBLAS 12: reuse the DLLs shipped with llama.cpp."""
    if sys.platform == "win32" and llama_bin.exists() and not _dll_handles:
        _dll_handles.append(os.add_dll_directory(str(llama_bin)))
        os.environ["PATH"] = f"{llama_bin}{os.pathsep}{os.environ.get('PATH', '')}"


class WhisperSTT:
    def __init__(
        self,
        model_dir: Path,
        compute_type: str = "int8_float16",
        device: str = "cuda",
        partials: bool = False,
        partial_every_ms: float = 300.0,
    ) -> None:
        from faster_whisper import WhisperModel

        self._model: Any = WhisperModel(
            str(model_dir), device=device, compute_type=compute_type, num_workers=2
        )
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="stt")
        self.partials = partials
        self.partial_every_ms = partial_every_ms
        self._priming: Any = None

    def _decode(self, audio: np.ndarray) -> str:
        segments, _ = self._model.transcribe(
            audio, language="en", beam_size=1, without_timestamps=True,
            condition_on_previous_text=False, vad_filter=False,
        )  # fmt: skip
        return "".join(s.text for s in segments).strip()

    def prime(self) -> None:
        """Wake the GPU (fire and forget); skipped while a priming decode is still running."""
        if self._priming is None or self._priming.done():
            self._priming = self._pool.submit(self._decode, np.zeros(8000, np.float32))

    def warm_up(self) -> None:
        self._decode(np.zeros(16000, np.float32))

    async def _run(self, audio: np.ndarray) -> str:
        return await asyncio.get_running_loop().run_in_executor(self._pool, self._decode, audio)

    async def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        if sample_rate != 16000:
            raise ValueError("WhisperSTT takes 16 kHz audio")
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        t0 = now_ms()
        text = await self._run(audio)
        return Transcript(text, True, t0, now_ms())

    async def transcribe_stream(
        self, audio: AsyncIterator[AudioFrame]
    ) -> AsyncIterator[Transcript]:
        """Partials while frames arrive (if enabled, at most one in flight), then the final."""
        chunks: list[bytes] = []
        pending: asyncio.Task[str] | None = None
        last_partial = now_ms()
        start = now_ms()
        async for frame in audio:
            chunks.append(frame.pcm)
            if pending is not None and pending.done():
                yield Transcript(pending.result(), False, start, now_ms())
                pending = None
            if (
                self.partials
                and pending is None
                and now_ms() - last_partial >= self.partial_every_ms
            ):
                last_partial = now_ms()
                buf = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float32) / 32768.0
                pending = asyncio.ensure_future(self._run(buf))
        yield await self.transcribe(b"".join(chunks), 16000)  # a partial still running is ignored

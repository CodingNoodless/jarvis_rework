"""Piper TTS on the CPU (D29; voice D34) behind the TTS interface.

Synthesis runs on one worker thread; audio is handed over chunk by chunk as Piper produces it
(Piper synthesizes sentence by sentence; the chunker sends clauses and sentences). `cancel()`
stops the current synthesis at the next chunk (barge-in) and drops what it has not yet
handed over.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from core.interfaces.types import AudioFrame


class PiperTTS:
    def __init__(self, model_path: Path) -> None:
        from piper import PiperVoice

        self._voice: Any = PiperVoice.load(str(model_path))
        self.sample_rate: int = int(self._voice.config.sample_rate)
        self.voice_name = model_path.stem
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
        self._active: set[threading.Event] = set()

    def _chunks(self, text: str) -> Iterator[bytes]:
        for chunk in self._voice.synthesize(text):
            yield chunk.audio_int16_bytes

    def synth_blocking(self, text: str) -> bytes:
        """The whole piece at once (phrase cache, warm-up)."""
        return b"".join(self._chunks(text))

    async def synthesize(self, text: str, *, voice: str | None = None) -> AsyncIterator[AudioFrame]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[bytes | None] = asyncio.Queue()
        stop = threading.Event()
        self._active.add(stop)

        def work() -> None:
            try:
                for pcm in self._chunks(text):
                    if stop.is_set():
                        break
                    loop.call_soon_threadsafe(q.put_nowait, pcm)
            finally:
                loop.call_soon_threadsafe(q.put_nowait, None)

        loop.run_in_executor(self._pool, work)
        try:
            while (pcm := await q.get()) is not None:
                if stop.is_set():
                    break
                yield AudioFrame(pcm, self.sample_rate)
        finally:
            stop.set()  # a cancelled caller stops the worker at its next chunk
            self._active.discard(stop)

    async def synthesize_stream(
        self, text: AsyncIterator[str], *, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        async for piece in text:
            async for frame in self.synthesize(piece, voice=voice):
                yield frame

    async def cancel(self) -> None:
        """Stop every synthesis in progress (barge-in)."""
        for stop in list(self._active):
            stop.set()

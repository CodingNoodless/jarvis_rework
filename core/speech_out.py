"""One reply attempt's audio path: pieces are synthesized in order the moment they arrive, and
their audio is held until the guard releases playback (D55: hold playback, never synthesis).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from core.chunker import speakable
from core.interfaces.audio import AudioSink
from core.interfaces.speech import TTS
from core.interfaces.types import AudioFrame
from core.telemetry import Telemetry, now_ms

CachedPhrase = Callable[[str], AudioFrame | None]


class SpeechOut:
    def __init__(
        self, tts: TTS, sink: AudioSink, telemetry: Telemetry, cached: CachedPhrase | None = None
    ) -> None:
        self.tts = tts
        self.sink = sink
        self.telemetry = telemetry
        self.cached = cached
        self.released = False
        self.release_ms: float | None = None
        self.first_audio_ready_ms: float | None = None
        self.first_to_sink_ms: float | None = None
        self.spoken: list[str] = []  # pieces whose audio reached the sink
        self._held: list[tuple[str, AudioFrame]] = []
        self._q: asyncio.Queue[str | AudioFrame | None] = asyncio.Queue()
        self._piece_names: list[str] = []
        self._sinkq: asyncio.Queue[AudioFrame | None] = asyncio.Queue()
        self._worker = asyncio.create_task(self._run())
        self._feeder = asyncio.create_task(self._feed())

    # --- input --------------------------------------------------------------------------------

    def say(self, text: str) -> None:
        """Queue a piece of reply text: a cached phrase plays from the cache, the rest is
        synthesized."""
        hit = self.cached(text) if self.cached is not None else None
        if hit is not None:
            self._piece_names.append(text)
            self._q.put_nowait(hit)
            return
        spoken = speakable(text)
        if spoken:
            self._piece_names.append(text)
            self._q.put_nowait(spoken)

    def release(self) -> None:
        """The guard passed: held audio goes to the sink, later audio goes straight through."""
        if self.released:
            return
        self.released = True
        self.release_ms = now_ms()
        held, self._held = self._held, []
        for name, frame in held:
            self._to_sink(name, frame)

    async def synthesized(self) -> None:
        """Wait until every queued piece is synthesized (and, if released, queued to the sink)."""
        self._q.put_nowait(None)
        await self._worker
        self._sinkq.put_nowait(None)
        await self._feeder

    async def cancel(self) -> None:
        """Drop everything not yet played: synthesis, held audio and (if released) the sink."""
        self._worker.cancel()  # closes the synthesis in progress (only this attempt's)
        self._feeder.cancel()
        for task in (self._worker, self._feeder):
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:  # cleanup must never raise: it runs on the failure path
                self.telemetry.event("speech_out_error", error=f"{type(e).__name__}: {e}")
        self._held.clear()
        if self.released:
            self.sink.stop()

    # --- worker -------------------------------------------------------------------------------

    def _to_sink(self, name: str, frame: AudioFrame) -> None:
        if self.first_to_sink_ms is None:
            self.first_to_sink_ms = now_ms()
        if not self.spoken or self.spoken[-1] is not name:
            self.spoken.append(name)
        self._sinkq.put_nowait(frame)

    async def _feed(self) -> None:
        while (frame := await self._sinkq.get()) is not None:
            await self.sink.play(frame)

    def _emit(self, name: str, frame: AudioFrame) -> None:
        if self.first_audio_ready_ms is None:
            self.first_audio_ready_ms = now_ms()
        if self.released:
            self._to_sink(name, frame)
        else:
            self._held.append((name, frame))

    async def _run(self) -> None:
        index = 0
        while (item := await self._q.get()) is not None:
            name = self._piece_names[index]
            index += 1
            if isinstance(item, AudioFrame):
                self._emit(name, item)
                continue
            t0 = now_ms()
            first = True
            async for frame in self.tts.synthesize(item):
                if first:
                    first = False
                    if self.first_audio_ready_ms is None:
                        self.telemetry.record("tts_first_chunk", t0, now_ms(), chars=len(item))
                self._emit(name, frame)

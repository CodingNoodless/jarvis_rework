"""Fakes for the voice path: scripted LLM, TTS that records synthesis, sink that records play."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence

from core.interfaces.types import (
    AudioFrame,
    ChatMessage,
    GenerationParams,
    LLMChunk,
    ProviderHealth,
    ToolCallProposal,
    ToolSpec,
)
from core.telemetry import now_ms

Script = tuple[str, tuple[ToolCallProposal, ...]] | Exception


class ScriptedLLM:
    """Each call streams the next scripted reply word by word (a delta per word)."""

    name = "fake"

    def __init__(self, *replies: Script, delay_s: float = 0.0) -> None:
        self.replies = list(replies)
        self.calls: list[list[ChatMessage]] = []
        self.delay_s = delay_s

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[ToolSpec] = (),
        params: GenerationParams | None = None,
    ) -> AsyncIterator[LLMChunk]:
        self.calls.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text, calls = reply
        words = text.split(" ") if text else []
        for i, w in enumerate(words):
            await asyncio.sleep(self.delay_s)
            yield LLMChunk(text_delta=w + (" " if i < len(words) - 1 else ""))
        if calls:
            yield LLMChunk(tool_call_started=True)
        yield LLMChunk(tool_calls=calls, finish_reason="tool_calls" if calls else "stop")

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True)


class FakeTTS:
    sample_rate = 16000

    def __init__(self, delay_s: float = 0.0) -> None:
        self.synthesized: list[tuple[str, float]] = []
        self.delay_s = delay_s
        self.cancelled = 0

    async def synthesize(self, text: str, *, voice: str | None = None) -> AsyncIterator[AudioFrame]:
        await asyncio.sleep(self.delay_s)
        self.synthesized.append((text, now_ms()))
        pcm = text.encode("utf-8")
        yield AudioFrame(pcm + b" " * (len(pcm) % 2), self.sample_rate)  # whole 16-bit samples

    async def synthesize_stream(
        self, text: AsyncIterator[str], *, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        async for piece in text:
            async for f in self.synthesize(piece):
                yield f

    async def cancel(self) -> None:
        self.cancelled += 1


class FakeSink:
    sample_rate = 16000

    def __init__(self) -> None:
        self.played: list[tuple[str, float]] = []
        self.stops = 0
        self._first: float | None = None

    def begin(self) -> None:
        self._first = None

    async def play(self, frame: AudioFrame) -> None:
        t = now_ms()
        self.played.append((frame.pcm.decode("utf-8").rstrip(" "), t))
        if self._first is None:
            self._first = t

    async def drain(self) -> float | None:
        await asyncio.sleep(0)
        return self.played[-1][1] if self.played else None

    def stop(self) -> float:
        self.stops += 1
        return now_ms()

    @property
    def playing(self) -> bool:
        return False

    @property
    def first_sample_ms(self) -> float | None:
        return self._first

    def text(self) -> str:
        return " ".join(p for p, _ in self.played)

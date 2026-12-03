"""Speech interfaces: speech-to-text, text-to-speech, voice activity and wake word."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from core.interfaces.types import AudioFrame, Transcript, VADEvent, WakeEvent


@runtime_checkable
class STT(Protocol):
    def transcribe_stream(self, audio: AsyncIterator[AudioFrame]) -> AsyncIterator[Transcript]:
        """Yield partial transcripts while audio arrives, then one final transcript."""
        ...

    async def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript: ...


@runtime_checkable
class TTS(Protocol):
    sample_rate: int

    def synthesize(self, text: str, *, voice: str | None = None) -> AsyncIterator[AudioFrame]:
        """Synthesize one piece of text (a clause or sentence), streamed as it is produced."""
        ...

    def synthesize_stream(
        self, text: AsyncIterator[str], *, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        """Synthesize streamed text into streamed audio, chunk by chunk."""
        ...

    async def cancel(self) -> None:
        """Stop synthesis immediately (barge-in)."""
        ...


@runtime_checkable
class VAD(Protocol):
    """Frame-level voice activity detection. `process` is synchronous and must stay under 1 ms."""

    frame_ms: int

    def process(self, frame: AudioFrame) -> VADEvent | None: ...

    def reset(self) -> None: ...


@runtime_checkable
class WakeWord(Protocol):
    """Frame-level wake word detection. `process` is synchronous and must stay cheap."""

    phrase: str

    def process(self, frame: AudioFrame) -> WakeEvent | None: ...

    def reset(self) -> None: ...

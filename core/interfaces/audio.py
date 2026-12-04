"""Audio endpoints: where frames come from and where speech goes.

Local audio (voice/local_audio.py) implements both today; gateway devices (WebRTC) implement the
same pair later. All times are ms on core.telemetry.now_ms, converted from the audio hardware's
clock where the backend has one, so the end-to-end latency gate is measured on that clock.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from core.interfaces.types import AudioFrame


@runtime_checkable
class AudioSource(Protocol):
    """Microphone frames, 16-bit mono PCM at `sample_rate`."""

    sample_rate: int

    def frames(self) -> AsyncIterator[AudioFrame]:
        """Frames in order; each `ts_ms` is the capture (ADC) time of its first sample."""
        ...


@runtime_checkable
class AudioSink(Protocol):
    """Speaker output, 16-bit mono PCM at `sample_rate`."""

    sample_rate: int

    def begin(self) -> None:
        """Start a new utterance: resets `first_sample_ms`."""
        ...

    async def play(self, frame: AudioFrame) -> None:
        """Queue a frame for playback (returns once queued, not once played)."""
        ...

    async def drain(self) -> float | None:
        """Wait until queued audio has played; the playout time of its last sample, or None."""
        ...

    def stop(self) -> float:
        """Drop queued audio now (barge-in); the time output went silent."""
        ...

    @property
    def playing(self) -> bool: ...

    @property
    def first_sample_ms(self) -> float | None:
        """Playout (DAC) time of the utterance's first non-silent sample, once it has played."""
        ...

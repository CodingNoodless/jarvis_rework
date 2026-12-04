"""Simulated audio endpoints for integration tests and the latency harness's self-test.

`ScriptedMic` plays 16 kHz clips (with silence between) in real time as 20 ms frames, stamped
on now_ms like a real mic's ADC time. `RecordingSink` plays nothing: a frame "plays" when it
is handed over, back to back like a device (its DAC time is when its first sample would be
heard), and it keeps every frame with that time. Hardware latency is not modelled: the self-test
measures the software stages; the live mode measures the real mic and speaker.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence

import numpy as np

from core.interfaces.types import AudioFrame
from core.telemetry import now_ms

FRAME = 320  # 20 ms at 16 kHz
SILENCE_LEVEL = 64


class ScriptedMic:
    sample_rate = 16000

    def __init__(
        self, clips: Sequence[np.ndarray], gap_s: float = 6.0, lead_s: float = 0.5
    ) -> None:
        self.clips = list(clips)
        self.gap_s = gap_s
        self.lead_s = lead_s
        self.clip_end_ms: list[float] = []  # ADC time of each clip's last voiced sample
        self.done = asyncio.Event()

    async def frames(self) -> AsyncIterator[AudioFrame]:
        lead = np.zeros(int(self.lead_s * 16000), np.int16)
        gap = np.zeros(int(self.gap_s * 16000), np.int16)
        t0 = now_ms()
        sent = 0
        for clip in self.clips:
            voiced = np.flatnonzero(np.abs(clip.astype(np.int32)) > SILENCE_LEVEL)
            last = int(voiced[-1]) if voiced.size else len(clip) - 1
            audio = np.concatenate([lead, clip, gap])
            self.clip_end_ms.append(t0 + (sent + len(lead) + last) * 1000 / 16000)
            for i in range(0, len(audio) - FRAME + 1, FRAME):
                ts = t0 + (sent + i) * 1000 / 16000
                if (wait := ts + 20 - now_ms()) > 0:  # deliver as the frame completes
                    await asyncio.sleep(wait / 1000)
                yield AudioFrame(audio[i : i + FRAME].tobytes(), 16000, 1, ts)
            sent += len(audio) - (len(audio) % FRAME)
        self.done.set()


class RecordingSink:
    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self.frames: list[tuple[float, bytes]] = []  # (DAC time of first sample, pcm)
        self._play_end = 0.0
        self._first: float | None = None
        self.stops: list[float] = []

    def begin(self) -> None:
        self._first = None

    async def play(self, frame: AudioFrame) -> None:
        start = max(now_ms(), self._play_end)
        self._play_end = start + len(frame.pcm) / 2 * 1000 / self.sample_rate
        self.frames.append((start, frame.pcm))
        if self._first is None:
            pcm = np.frombuffer(frame.pcm, np.int16)
            loud = np.flatnonzero(np.abs(pcm.astype(np.int32)) > SILENCE_LEVEL)
            if loud.size:
                self._first = start + loud[0] * 1000 / self.sample_rate

    async def drain(self) -> float | None:
        if (wait := self._play_end - now_ms()) > 0:
            await asyncio.sleep(wait / 1000)
        return self._play_end if self.frames else None

    def stop(self) -> float:
        t = now_ms()
        self._play_end = min(self._play_end, t)
        self.stops.append(t)
        return t

    @property
    def playing(self) -> bool:
        return self._play_end > now_ms()

    @property
    def first_sample_ms(self) -> float | None:
        return self._first

"""Local microphone and speaker (or a Bluetooth headset such as the glasses) via PortAudio.

`LocalMic` is an AudioSource: 16 kHz mono int16 in 20 ms frames, each stamped with the ADC time
of its first sample. `LocalSpeaker` is an AudioSink at the TTS rate; it records the DAC time of
the first non-silent sample of each utterance and of the last sample played.

PortAudio reports ADC / DAC times on its stream clock. Every callback maps them onto
core.telemetry.now_ms with the offset (now_ms - stream currentTime) measured in that callback,
so input and output times share one clock and the latency gate is measured at the hardware
(D55: end of speech = ADC time, first audio = DAC time).

WASAPI shared mode with auto-convert is the default host API: it accepts 16 kHz in and the TTS
rate out on any device, including the glasses' hands-free profile.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any

import numpy as np

from core.interfaces.types import AudioFrame
from core.telemetry import now_ms

MIC_RATE = 16000
FRAME_MS = 20
SILENCE_LEVEL = 64  # |int16| at or below this counts as silence (about -54 dBFS)

OutputTap = Callable[[np.ndarray, float], None]
"""Called from the audio thread with each output block and its DAC time (ms); keep it cheap."""
InputTap = Callable[[np.ndarray, float], None]


def _sd() -> Any:
    import sounddevice as sd  # deferred: needs the PortAudio library at import time

    return sd


def resolve_device(spec: str | None, kind: str, hostapi: str = "WASAPI") -> int | None:
    """A device index from an index or a name substring, within the host API; None = default."""
    sd = _sd()
    apis = [i for i, h in enumerate(sd.query_hostapis()) if hostapi.lower() in h["name"].lower()]
    if not apis:
        raise RuntimeError(f"no {hostapi} host API")
    api = apis[0]
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    if spec is None:
        default = sd.query_hostapis(api)[f"default_{kind}_device"]
        return int(default) if default >= 0 else None
    if spec.strip().isdigit():
        return int(spec)
    want = spec.strip().lower()
    found = [(i, str(d["name"])) for i, d in enumerate(sd.query_devices())
             if d["hostapi"] == api and d[key] > 0 and want in str(d["name"]).lower()]  # fmt: skip
    return pick_device(found, spec, kind, hostapi)


def pick_device(found: list[tuple[int, str]], spec: str, kind: str, hostapi: str) -> int:
    """One device for a name: the only match, or the exact name among several. Several partial
    matches are an error, not a guess: a Bluetooth headset has a hands-free "Headset" output and
    a stereo "Headphones" output, and the stereo one goes silent while its mic is open."""
    if len(found) == 1:
        return found[0][0]
    exact = [i for i, name in found if name.lower() == spec.strip().lower()]
    if len(exact) == 1:
        return exact[0]
    if not found:
        raise RuntimeError(f"no {hostapi} {kind} device matching {spec!r} (see --list-devices)")
    names = "; ".join(f"{i}: {name}" for i, name in found)
    raise RuntimeError(
        f"{len(found)} {hostapi} {kind} devices match {spec!r}: {names}. "
        "Pass the index or the full name."
    )


def _extra(hostapi: str) -> Any:
    sd = _sd()
    return sd.WasapiSettings(auto_convert=True) if hostapi.upper() == "WASAPI" else None


class LocalMic:
    """AudioSource over a PortAudio input stream."""

    def __init__(
        self, device: str | None = None, hostapi: str = "WASAPI", tap: InputTap | None = None
    ) -> None:
        self.sample_rate = MIC_RATE
        self.frame_samples = MIC_RATE * FRAME_MS // 1000
        self.device_spec = device
        self.device: int | None = None
        self.hostapi = hostapi
        self.tap = tap
        self.overflows = 0
        self._q: asyncio.Queue[AudioFrame] = asyncio.Queue(maxsize=500)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stream: Any = None

    def device_name(self) -> str:
        return str(_sd().query_devices(self.device)["name"]) if self.device is not None else "?"

    def _callback(self, indata: np.ndarray, frames: int, time: Any, status: Any) -> None:
        if status.input_overflow:
            self.overflows += 1
        adc_ms = now_ms() - (time.currentTime - time.inputBufferAdcTime) * 1000.0
        block = indata[:, 0].copy()
        if self.tap is not None:
            self.tap(block, adc_ms)
        frame = AudioFrame(block.tobytes(), MIC_RATE, 1, adc_ms)
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._put, frame)

    def _put(self, frame: AudioFrame) -> None:
        if self._q.full():  # the consumer stalled: drop the oldest, never block the audio thread
            self._q.get_nowait()
            self.overflows += 1
        self._q.put_nowait(frame)

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.device = resolve_device(self.device_spec, "input", self.hostapi)
        self._stream = _sd().InputStream(
            samplerate=MIC_RATE, channels=1, dtype="int16", blocksize=self.frame_samples,
            device=self.device, latency="low", extra_settings=_extra(self.hostapi),
            callback=self._callback,
        )  # fmt: skip
        self._stream.start()

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    async def frames(self) -> AsyncIterator[AudioFrame]:
        if self._stream is None:
            self.start()
        while True:
            yield await self._q.get()


class LocalSpeaker:
    """AudioSink over a PortAudio output stream at the TTS sample rate."""

    def __init__(
        self,
        sample_rate: int,
        device: str | None = None,
        hostapi: str = "WASAPI",
        tap: OutputTap | None = None,
        blocksize: int = 256,
    ) -> None:
        self.sample_rate = sample_rate
        self.device_spec = device
        self.device: int | None = None
        self.hostapi = hostapi
        self.tap = tap
        self.blocksize = blocksize
        self.underflows = 0
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._offset = 0  # samples already played from _chunks[0]
        self._first_ms: float | None = None
        self._last_ms: float | None = None  # DAC time just after the last real sample
        self._stream: Any = None

    def device_name(self) -> str:
        return str(_sd().query_devices(self.device)["name"]) if self.device is not None else "?"

    # --- audio thread ----------------------------------------------------------------------

    def _callback(self, outdata: np.ndarray, frames: int, time: Any, status: Any) -> None:
        if status.output_underflow:
            self.underflows += 1
        dac_ms = now_ms() + (time.outputBufferDacTime - time.currentTime) * 1000.0
        out = outdata[:, 0]
        filled = 0
        with self._lock:
            while filled < frames and self._chunks:
                head = self._chunks[0]
                n = min(frames - filled, len(head) - self._offset)
                out[filled : filled + n] = head[self._offset : self._offset + n]
                filled += n
                self._offset += n
                if self._offset >= len(head):
                    self._chunks.popleft()
                    self._offset = 0
            if filled:
                if self._first_ms is None:
                    loud = np.flatnonzero(np.abs(out[:filled].astype(np.int32)) > SILENCE_LEVEL)
                    if loud.size:
                        self._first_ms = dac_ms + loud[0] * 1000.0 / self.sample_rate
                self._last_ms = dac_ms + filled * 1000.0 / self.sample_rate
        out[filled:] = 0
        if self.tap is not None:
            self.tap(out.copy(), dac_ms)

    # --- AudioSink ---------------------------------------------------------------------------

    def start(self) -> None:
        self.device = resolve_device(self.device_spec, "output", self.hostapi)
        self._stream = _sd().OutputStream(
            samplerate=self.sample_rate, channels=1, dtype="int16", blocksize=self.blocksize,
            device=self.device, latency="low", extra_settings=_extra(self.hostapi),
            callback=self._callback,
        )  # fmt: skip
        self._stream.start()

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def begin(self) -> None:
        with self._lock:
            self._first_ms = None
            self._last_ms = None

    async def play(self, frame: AudioFrame) -> None:
        if self._stream is None:
            self.start()
        pcm = np.frombuffer(frame.pcm, dtype=np.int16)
        with self._lock:
            self._chunks.append(pcm)

    async def drain(self) -> float | None:
        while True:
            with self._lock:
                pending = bool(self._chunks)
                last = self._last_ms
            if not pending:
                break
            await asyncio.sleep(0.01)
        if last is not None and (wait := last - now_ms()) > 0:
            await asyncio.sleep(wait / 1000.0)
        return last

    def stop(self) -> float:
        with self._lock:
            self._chunks.clear()
            self._offset = 0
            last = self._last_ms
        # Samples already handed to the device still play out; silence starts after them.
        return max(now_ms(), last) if last is not None else now_ms()

    @property
    def playing(self) -> bool:
        with self._lock:
            return bool(self._chunks) or (self._last_ms is not None and self._last_ms > now_ms())

    @property
    def first_sample_ms(self) -> float | None:
        with self._lock:
            return self._first_ms

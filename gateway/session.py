"""One phone connection (D66): tap-to-talk over a WebSocket.

Protocol (JSON text frames; audio as binary frames):

  phone → Core
    {"type": "hello", "token": "...", "mic": "label"}   first message; else the socket closes
    {"type": "start"}                                     the button is down: audio follows
    <binary>                                              16 kHz mono 16-bit PCM
    {"type": "end", "t": <client ms>}                     released: transcribe and answer
    {"type": "cancel"}                                    a tap too short to be speech
    {"type": "interrupt"}                                 stop JARVIS now (tap while it speaks)
    {"type": "metrics", "release_to_audio_ms": n, ...}   measured on the phone
    {"type": "audio_info", "ctx_rate": n, "track_rate": n, ...}   what iOS applied (O59)
    {"type": "ping"}

  Core → phone
    {"type": "ready", "device": "...", "max_tier": 1}
    {"type": "state", "state": "idle|listening|thinking|speaking"}
    {"type": "transcript", "text": "..."}                 what JARVIS heard
    {"type": "audio_start", "sample_rate": 22050, "turn": id}
    <binary>                                              JARVIS's voice, 16-bit mono PCM
    {"type": "audio_end", "turn": id}
    {"type": "reply", "turn": id, "text": spoken, "display": full text (code, steps; D51)}
    {"type": "error", "message": "..."}
    {"type": "pong"}

The turn runs on the one Orchestrator (same conversation, transcripts, flag command), tagged
device="phone", with its speech sent only to this socket, and tools capped at the phone's tier.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import wave
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from core.interfaces.types import AudioFrame
from core.telemetry import Telemetry, now_ms

MAX_UTTERANCE_BYTES = 16000 * 2 * 60  # 60 s
MIN_UTTERANCE_BYTES = 16000 * 2 // 5  # 200 ms: shorter is a tap, not speech
PRIME_EVERY_BYTES = 16000  # 0.5 s: keep the GPU clocks up while the user talks (as the desk does)

Send = Callable[[dict[str, Any] | bytes], Awaitable[None]]


class TurnLike(Protocol):
    request_id: str
    reply: str
    display: list[str]
    cancelled: bool


class Brain(Protocol):
    """What a phone session needs from the Core."""

    async def transcribe(self, pcm16k: bytes) -> str: ...

    async def turn(self, text: str, sink: PhoneSink) -> TurnLike: ...


class PhoneSink:
    """AudioSink that streams JARVIS's speech to one phone. "Played" means sent: the phone
    reports when it actually started playing (release_to_audio_ms)."""

    def __init__(self, send: Send, on_first: Callable[[], Awaitable[None]] | None = None) -> None:
        self.send = send
        self.on_first = on_first
        self.sample_rate = 22050
        self.turn = ""
        self._first: float | None = None
        self._last: float | None = None
        self._started = False
        self._stopped = False

    def begin(self) -> None:
        self._first = self._last = None
        self._started = self._stopped = False

    async def play(self, frame: AudioFrame) -> None:
        if self._stopped or not frame.pcm:
            return
        if not self._started:
            self._started = True
            self.sample_rate = frame.sample_rate
            await self.send({"type": "audio_start", "sample_rate": frame.sample_rate,
                             "turn": self.turn})  # fmt: skip
        await self.send(frame.pcm)
        self._last = now_ms()
        if self._first is None:
            self._first = self._last
            if self.on_first is not None:
                await self.on_first()

    async def drain(self) -> float | None:
        return self._last

    def stop(self) -> float:
        self._stopped = True
        return now_ms()

    @property
    def playing(self) -> bool:
        return self._started and not self._stopped

    @property
    def first_sample_ms(self) -> float | None:
        return self._first


def save_utterance(folder: Path, pcm16k: bytes, text: str) -> Path:
    """O59 diagnostic: one phone utterance as 16 kHz WAV, with what STT heard beside it."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / time.strftime("%Y%m%d-%H%M%S")
    n = 0
    while stem.with_name(f"{stem.name}-{n}.wav").exists():
        n += 1
    path = stem.with_name(f"{stem.name}-{n}.wav")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm16k)
    path.with_suffix(".txt").write_text(text, encoding="utf-8")
    return path


class PhoneSession:
    def __init__(
        self, send: Send, brain: Brain, telemetry: Telemetry, debug_dir: Path | None = None
    ) -> None:
        self.send = send
        self.debug_dir = debug_dir  # O59: keep each utterance's audio here (off unless set)
        self.brain = brain
        self.telemetry = telemetry
        self.buf = bytearray()
        self.recording = False
        self.task: asyncio.Task[None] | None = None
        self.sink: PhoneSink | None = None

    # --- messages ---------------------------------------------------------------------------

    async def on_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "start":
            await self.interrupt()  # talking over JARVIS stops it
            self.buf.clear()
            self.recording = True
            await self.state("listening")
        elif kind == "end":
            self.recording = False
            pcm = bytes(self.buf)
            self.buf.clear()
            if len(pcm) < MIN_UTTERANCE_BYTES:
                await self.state("idle")
                return
            self.task = asyncio.create_task(self._turn(pcm, now_ms()))
        elif kind == "cancel":
            self.recording = False
            self.buf.clear()
            await self.state("idle")
        elif kind == "interrupt":
            await self.interrupt()
            await self.state("idle")
        elif kind == "metrics":
            ms = msg.get("release_to_audio_ms")
            if isinstance(ms, int | float):
                t = now_ms()
                self.telemetry.record("phone_release_to_audio", t - float(ms), t,
                                      turn=str(msg.get("turn", "")))  # fmt: skip
        elif kind == "audio_info":
            info = {k: v if isinstance(v, int | float | bool) else str(v)[:120]
                    for k, v in msg.items() if k != "type" and v is not None}  # fmt: skip
            self.telemetry.event("phone_audio_info", **info)
        elif kind == "ping":
            await self.send({"type": "pong"})

    def on_audio(self, data: bytes) -> None:
        if self.recording and len(self.buf) + len(data) <= MAX_UTTERANCE_BYTES:
            before = len(self.buf)
            self.buf.extend(data)
            if before // PRIME_EVERY_BYTES != len(self.buf) // PRIME_EVERY_BYTES or not before:
                self._prime()

    def _prime(self) -> None:
        prime = getattr(self.brain, "prime", None)
        if prime is not None:
            prime()

    async def interrupt(self) -> None:
        if self.sink is not None:
            self.sink.stop()
        if self.task is not None and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.telemetry.event("phone_interrupt")
        self.task = None

    async def close(self) -> None:
        await self.interrupt()

    async def state(self, s: str) -> None:
        with contextlib.suppress(Exception):
            await self.send({"type": "state", "state": s})

    # --- one turn ---------------------------------------------------------------------------

    async def _turn(self, pcm: bytes, released: float) -> None:
        await self.state("thinking")
        try:
            with self.telemetry.span("phone_stt", audio_ms=len(pcm) // 32):
                text = await self.brain.transcribe(pcm)
            if self.debug_dir is not None:
                await asyncio.to_thread(save_utterance, self.debug_dir, pcm, text)
            await self.send({"type": "transcript", "text": text})
            if not text.strip():
                await self.send({"type": "reply", "turn": "", "text": "", "display": ""})
                await self.state("idle")
                return

            async def first() -> None:
                self.telemetry.record("phone_first_audio_sent", released, now_ms())
                await self.state("speaking")

            self.sink = PhoneSink(self.send, first)
            res = await self.brain.turn(text, self.sink)
            self.sink.turn = res.request_id
            await self.send({"type": "audio_end", "turn": res.request_id})
            display = "\n\n".join(p for p in res.display if p.strip())
            await self.send(
                {"type": "reply", "turn": res.request_id, "text": res.reply, "display": display}
            )
            await self.state("idle")
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await self.send({"type": "audio_end", "turn": ""})
            raise
        except Exception as e:  # never leave the phone hanging
            self.telemetry.event("phone_error", error=f"{type(e).__name__}: {e}")
            with contextlib.suppress(Exception):
                await self.send({"type": "error", "message": "I may be malfunctioning, sir."})
                await self.state("idle")
        finally:
            self.sink = None

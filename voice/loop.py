"""The voice loop: wake word, turns, the 8-second follow-up window and barge-in.

States: IDLE → LISTENING → THINKING → SPEAKING → FOLLOW_UP → IDLE.

- IDLE: only the wake word starts a turn ("hey jarvis" for v0, D55). The command may follow in
  the same breath ("Hey Jarvis, what time is it?") or after a pause.
- LISTENING / FOLLOW_UP: speech starts an utterance directly, no wake word needed. FOLLOW_UP
  lasts `followup_s` after JARVIS's last audio sample, then back to IDLE.
- THINKING / SPEAKING: barge-in cancels the turn (STT, model, synthesis, output) and listens.
  `barge_in="any"`: any speech barges in (a headset or the glasses: no echo).
  `barge_in="wake"`: only the wake word does (speakers, until echo cancellation lands, D55),
  so JARVIS's own voice never interrupts it.
  `barge_in="off"`: nothing interrupts a reply (speakers in daily use, owner 2026-12-03, until
  echo cancellation lands).
- Unprompted lines (D65): when a timer, alarm or reminder is due, it is spoken in a gap (no
  speech, no reply running, `announce_gap_ms` of quiet), one line each, then FOLLOW_UP. A
  barge-in cancels it like any reply.
- An utterance cut at a natural pause: if speech resumes within `merge_ms` of the cut and
  before any reply audio plays, the turn is cancelled and the two parts are merged.

Spans: eos (end of speech → the VAD event), stt_final, barge_in (speech onset → output
stopped); the orchestrator adds the rest, including the gate (end of speech → first audio).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from core.interfaces.audio import AudioSink, AudioSource
from core.interfaces.speech import STT, VAD, WakeWord
from core.interfaces.types import AudioFrame, VADEventKind
from core.telemetry import Telemetry, now_ms

PRIME_EVERY_MS = 500.0


class State(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    FOLLOW_UP = "follow_up"


class TurnRunner(Protocol):
    async def run_turn(self, transcript: str, *, speech_end_ms: float | None = None) -> object: ...


_WAKE_PREFIX = re.compile(r"^\W*(hey|hi|okay|ok)?[\s,]*j[ae]rv[ie]s\W*", re.I)


def strip_wake(text: str) -> str:
    """The command without a leading wake phrase ("Hey Jarvis, what time is it?")."""
    return _WAKE_PREFIX.sub("", text, count=1).strip()


@dataclass
class LoopConfig:
    followup_s: float = 8.0
    preroll_ms: float = 300.0
    merge_ms: float = 600.0
    max_utterance_s: float = 30.0
    barge_in: Literal["any", "wake", "off"] = "any"
    announce_gap_ms: float = 2000.0  # quiet needed before an unprompted line (D65)


class VoiceLoop:
    def __init__(
        self,
        source: AudioSource,
        sink: AudioSink,
        vad: VAD,
        wake: WakeWord,
        stt: STT,
        turns: TurnRunner,
        telemetry: Telemetry,
        cfg: LoopConfig | None = None,
        on_state: Callable[[State], None] | None = None,
        on_text: Callable[[str, str], None] | None = None,
        pending: Callable[[], list[str]] | None = None,
        announce: Callable[[str], Awaitable[object]] | None = None,
    ) -> None:
        self.source = source
        self.pending = pending  # due timer/alarm/reminder lines (D65)
        self.announce = announce
        self.sink = sink
        self.vad = vad
        self.wake = wake
        self.stt = stt
        self.turns = turns
        self.telemetry = telemetry
        self.cfg = cfg or LoopConfig()
        self.on_state = on_state
        self.on_text = on_text
        self.state = State.IDLE
        self.followup_until = 0.0
        self.task: asyncio.Task[None] | None = None
        self.barge_ins: list[float] = []  # onset → output stopped, ms
        frames = int(self.cfg.preroll_ms / 20) + 1
        self._preroll: deque[AudioFrame] = deque(maxlen=frames)
        self._utt: list[AudioFrame] = []
        self._in_speech = False
        self._last_utt: list[AudioFrame] = []
        self._last_end_ms = 0.0
        self._turn_audio_started = False
        self._last_prime_ms = -1e18
        self._quiet_since = now_ms()

    # --- state --------------------------------------------------------------------------------

    def _set(self, s: State) -> None:
        if s is not self.state:
            self.state = s
            if s is State.IDLE:
                self.wake.reset()  # its feature buffer has gaps from the states that skip it
            self.telemetry.event("state", state=s.value)
            if self.on_state is not None:
                self.on_state(s)

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    # --- frames -------------------------------------------------------------------------------

    async def run(self) -> None:
        async for frame in self.source.frames():
            await self.on_frame(frame)

    async def on_frame(self, frame: AudioFrame) -> None:
        t = frame.ts_ms
        if self.busy and self.state is State.THINKING and self.sink.playing:
            self._turn_audio_started = True
            self._set(State.SPEAKING)
        if self.state is State.FOLLOW_UP and not self._in_speech and now_ms() > self.followup_until:
            self._set(State.IDLE)
        woke = None
        if self.state is State.IDLE or (self.busy and self.cfg.barge_in == "wake"):
            woke = self.wake.process(frame)
        ev = self.vad.process(frame)
        if self._in_speech or (ev is not None and ev.kind is VADEventKind.SPEECH_START):
            if not self._in_speech:
                self._utt = list(self._preroll)
            self._utt.append(frame)
        else:
            self._preroll.append(frame)

        if ev is not None and ev.kind is VADEventKind.SPEECH_START:
            self._in_speech = True
            await self._on_speech_start(ev.ts_ms)
        if self._in_speech:
            self._prime(t)
        if woke is not None:
            self.telemetry.event("wake", score=round(woke.score, 3))
            if self.busy:
                await self._barge_in(woke.ts_ms, via="wake")
            if self.state is State.IDLE:
                self._set(State.LISTENING)
                self.followup_until = now_ms() + self.cfg.followup_s * 1000
        if ev is not None and ev.kind is VADEventKind.SPEECH_END:
            self._in_speech = False
            await self._on_speech_end(ev.ts_ms)
        elif self._in_speech and len(self._utt) * 20 > self.cfg.max_utterance_s * 1000:
            self._in_speech = False
            await self._on_speech_end(t)
        if self.state is State.LISTENING and not self._in_speech and now_ms() > self.followup_until:
            self._set(State.IDLE)
        if self._in_speech:
            self._quiet_since = now_ms()
        if self.pending is not None and self._gap():
            lines = self.pending()
            if lines:
                self._start_announcement(" ".join(lines))

    # --- unprompted lines (timers, alarms, reminders; D65) -----------------------------------

    def _gap(self) -> bool:
        """A gap in the conversation: nobody speaking, no reply running, and quiet for a bit."""
        return (
            self.announce is not None
            and not self.busy
            and not self._in_speech
            and self.state in (State.IDLE, State.FOLLOW_UP)
            and now_ms() - self._quiet_since >= self.cfg.announce_gap_ms
        )

    def _start_announcement(self, text: str) -> None:
        assert self.announce is not None
        self.telemetry.event("announce", chars=len(text))
        if self.on_text is not None:
            self.on_text("jarvis", text)
        self._turn_audio_started = False
        self._set(State.THINKING)
        self.task = asyncio.create_task(self._announce_task(text))

    async def _announce_task(self, text: str) -> None:
        assert self.announce is not None
        await self.announce(text)  # a barge-in cancels it like any reply
        self._set(State.FOLLOW_UP)
        self.followup_until = now_ms() + self.cfg.followup_s * 1000
        self._quiet_since = now_ms()

    def _prime(self, t: float) -> None:
        """Keep the GPU clocks up while the user speaks, so the final decode is fast: the
        clocks drop ~2 s after the last GPU work (decode 350 ms instead of ~150 ms)."""
        if t - self._last_prime_ms >= PRIME_EVERY_MS:
            prime = getattr(self.stt, "prime", None)
            if prime is not None:
                prime()
                self._last_prime_ms = t

    async def _on_speech_start(self, onset_ms: float) -> None:
        if not self.busy:
            return
        recent = onset_ms - self._last_end_ms <= self.cfg.merge_ms
        if recent and not self._turn_audio_started:
            # the user was still talking: cancel and merge with the previous part
            await self._cancel_turn()
            self._utt = [*self._last_utt, *self._utt]
            self.telemetry.event("utterance_merged")
            self._set(State.LISTENING)
            return
        if self.cfg.barge_in == "any":
            await self._barge_in(onset_ms, via="speech")

    async def _barge_in(self, onset_ms: float, *, via: str) -> None:
        await self._cancel_turn()
        stopped = self.sink.stop()
        ms = max(0.0, stopped - onset_ms)
        self.barge_ins.append(ms)
        self.telemetry.record("barge_in", onset_ms, stopped, via=via)
        self._set(State.LISTENING)
        self.followup_until = now_ms() + self.cfg.followup_s * 1000

    async def _cancel_turn(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        self.task = None

    async def _on_speech_end(self, end_ms: float) -> None:
        self.telemetry.record("eos", end_ms, now_ms())
        utt, self._utt = self._utt, []
        if self.state not in (State.LISTENING, State.FOLLOW_UP):
            return  # IDLE without a wake word, or speech during a turn that did not barge in
        self._last_utt = utt
        self._last_end_ms = end_ms
        self._turn_audio_started = False
        self._set(State.THINKING)
        self.task = asyncio.create_task(self._turn(utt, end_ms))

    async def _turn(self, utt: list[AudioFrame], end_ms: float) -> None:
        pcm = b"".join(f.pcm for f in utt)
        with self.telemetry.span("stt_final", audio_ms=len(pcm) // 32) as extra:
            tr = await self.stt.transcribe(pcm, 16000)
            extra["chars"] = len(tr.text)
        text = strip_wake(tr.text)
        if self.on_text is not None:
            self.on_text("you", tr.text)
        if not text:  # just the wake word: keep listening
            self._set(State.LISTENING)
            self.followup_until = now_ms() + self.cfg.followup_s * 1000
            return
        res = await self.turns.run_turn(text, speech_end_ms=end_ms)
        if self.on_text is not None:
            self.on_text("jarvis", str(getattr(res, "reply", "")))
        self._set(State.FOLLOW_UP)
        self.followup_until = now_ms() + self.cfg.followup_s * 1000
        self._quiet_since = now_ms()


async def run_forever(loop: VoiceLoop, stop: Callable[[], Awaitable[None]] | None = None) -> None:
    try:
        await loop.run()
    finally:
        await loop._cancel_turn()  # pyright: ignore[reportPrivateUsage]
        if stop is not None:
            await stop()

"""The voice loop state machine with scripted VAD / wake events and fake STT, turns and sink."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Literal

from core.interfaces.types import AudioFrame, Transcript, VADEvent, VADEventKind, WakeEvent
from core.telemetry import MemorySink, Telemetry, now_ms
from tests.core.fakes import FakeSink
from voice.loop import LoopConfig, State, VoiceLoop, strip_wake

S, E = VADEventKind.SPEECH_START, VADEventKind.SPEECH_END


class ScriptVAD:
    frame_ms = 20

    def __init__(self) -> None:
        self.next: VADEventKind | None = None

    def process(self, frame: AudioFrame) -> VADEvent | None:
        k, self.next = self.next, None
        return VADEvent(k, frame.ts_ms) if k else None

    def reset(self) -> None:
        pass


class ScriptWake:
    phrase = "hey jarvis"

    def __init__(self) -> None:
        self.fire = False
        self.resets = 0
        self.seen = 0

    def process(self, frame: AudioFrame) -> WakeEvent | None:
        self.seen += 1
        f, self.fire = self.fire, False
        return WakeEvent(0.9, frame.ts_ms) if f else None

    def reset(self) -> None:
        self.resets += 1


class FakeSTT:
    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)

    async def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        text = self.texts.pop(0)  # consumed even if the call is cancelled
        await asyncio.sleep(0)
        return Transcript(text, True, 0, 0)

    def transcribe_stream(self, audio):  # type: ignore[no-untyped-def]
        raise NotImplementedError


class Turns:
    def __init__(self, sink: FakeSink, speak_s: float = 0.0) -> None:
        self.sink = sink
        self.speak_s = speak_s
        self.got: list[str] = []
        self.cancelled = 0

    async def run_turn(self, transcript: str, *, speech_end_ms: float | None = None) -> object:
        self.got.append(transcript)
        try:
            if self.speak_s:
                self.playing = True
                await asyncio.sleep(self.speak_s)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return type("R", (), {"reply": "ok"})()


class Sink(FakeSink):
    def __init__(self) -> None:
        super().__init__()
        self.is_playing = False

    @property
    def playing(self) -> bool:
        return self.is_playing


class NoSource:
    sample_rate = 16000

    async def frames(self) -> AsyncIterator[AudioFrame]:
        return
        yield


def make(
    stt: FakeSTT,
    *,
    speak_s: float = 0.0,
    barge_in: Literal["any", "wake", "off"] = "any",
    followup_s: float = 8.0,
):  # type: ignore[no-untyped-def]
    vad, wake, sink = ScriptVAD(), ScriptWake(), Sink()
    turns = Turns(sink, speak_s)
    loop = VoiceLoop(
        NoSource(),
        sink,
        vad,
        wake,
        stt,
        turns,
        Telemetry(MemorySink()),  # type: ignore[arg-type]
        LoopConfig(followup_s=followup_s, barge_in=barge_in),
    )  # type: ignore[arg-type]
    return loop, vad, wake, sink, turns


T = [0.0]


async def frame(
    loop: VoiceLoop,
    vad: ScriptVAD | None = None,
    ev: VADEventKind | None = None,
    *,
    wake: ScriptWake | None = None,
) -> None:
    if vad is not None:
        vad.next = ev
    if wake is not None:
        wake.fire = True
    T[0] += 20
    await loop.on_frame(AudioFrame(b"\0" * 640, 16000, 1, now_ms()))


async def utterance(loop: VoiceLoop, vad: ScriptVAD, *, wake: ScriptWake | None = None) -> None:
    await frame(loop, vad, S)
    await frame(loop, wake=wake)
    await frame(loop)
    await frame(loop, vad, E)


async def settle(loop: VoiceLoop) -> None:
    if loop.task is not None:
        await loop.task


def test_strip_wake() -> None:
    assert strip_wake("Hey Jarvis, what time is it?") == "what time is it?"
    assert strip_wake("Jarvis. Lights.") == "Lights."
    assert strip_wake("Hey Jarvis.") == ""
    assert strip_wake("What time is it?") == "What time is it?"


async def test_speech_without_wake_word_is_ignored_when_idle() -> None:
    loop, vad, _, _, turns = make(FakeSTT("hello"))
    await utterance(loop, vad)
    assert loop.state is State.IDLE
    assert turns.got == []


async def test_wake_word_then_command_runs_a_turn_then_follow_up() -> None:
    loop, vad, wake, _, turns = make(FakeSTT("Hey Jarvis, what time is it?", "And in Tokyo?"))
    await utterance(loop, vad, wake=wake)
    await settle(loop)
    assert turns.got == ["what time is it?"]
    assert loop.state is State.FOLLOW_UP
    # follow-up: no wake word needed
    await utterance(loop, vad)
    await settle(loop)
    assert turns.got == ["what time is it?", "And in Tokyo?"]


async def test_wake_word_alone_keeps_listening() -> None:
    loop, vad, wake, _, turns = make(FakeSTT("Hey Jarvis.", "Lights on."))
    await utterance(loop, vad, wake=wake)
    await settle(loop)
    assert turns.got == []
    assert loop.state is State.LISTENING
    await utterance(loop, vad)
    await settle(loop)
    assert turns.got == ["Lights on."]


async def test_follow_up_window_times_out_to_idle() -> None:
    loop, vad, wake, _, turns = make(FakeSTT("Hey Jarvis, hi.", "ignored"), followup_s=0.05)
    await utterance(loop, vad, wake=wake)
    await settle(loop)
    assert loop.state is State.FOLLOW_UP
    await asyncio.sleep(0.08)
    await frame(loop)
    assert loop.state is State.IDLE
    assert wake.resets >= 1
    await utterance(loop, vad)
    await settle(loop)
    assert turns.got == ["hi."]


async def test_barge_in_stops_output_within_200_ms() -> None:
    loop, vad, wake, sink, turns = make(
        FakeSTT("Hey Jarvis, tell me a story.", "Stop."), speak_s=5.0
    )
    await utterance(loop, vad, wake=wake)
    await asyncio.sleep(0.01)
    sink.is_playing = True
    await frame(loop)  # notices playback
    assert loop.state is State.SPEAKING
    t0 = now_ms()
    await frame(loop, vad, S)  # user talks over JARVIS
    assert now_ms() - t0 < 200
    assert turns.cancelled == 1
    assert sink.stops == 1
    assert loop.state is State.LISTENING
    assert loop.barge_ins
    assert loop.barge_ins[0] < 200
    sink.is_playing = False
    turns.speak_s = 0.0
    await frame(loop)
    await frame(loop, vad, E)
    await settle(loop)
    assert turns.got[-1] == "Stop."


async def test_wake_only_barge_in_ignores_plain_speech() -> None:
    loop, vad, wake, sink, turns = make(
        FakeSTT("Hey Jarvis, story.", "Hey Jarvis, stop."), speak_s=5.0, barge_in="wake"
    )
    await utterance(loop, vad, wake=wake)
    await asyncio.sleep(0.01)
    sink.is_playing = True
    await frame(loop)
    await frame(loop, vad, S)  # its own voice through the speakers: no barge-in
    assert turns.cancelled == 0
    await frame(loop, wake=wake)  # the wake word does barge in
    assert turns.cancelled == 1
    assert loop.state is State.LISTENING


async def test_barge_in_off_ignores_speech_and_the_wake_word() -> None:
    loop, vad, wake, sink, turns = make(
        FakeSTT("Hey Jarvis, story.", "Hey Jarvis, stop."), speak_s=5.0, barge_in="off"
    )
    await utterance(loop, vad, wake=wake)
    await asyncio.sleep(0.01)
    sink.is_playing = True
    await frame(loop)
    await frame(loop, vad, S)  # speakers: JARVIS's own voice
    await frame(loop, wake=wake)
    assert turns.cancelled == 0


async def test_resumed_speech_before_reply_audio_is_merged() -> None:
    loop, vad, wake, _, turns = make(
        FakeSTT("Hey Jarvis, set a timer", "Hey Jarvis, set a timer for ten minutes"), speak_s=5.0
    )
    await utterance(loop, vad, wake=wake)
    await asyncio.sleep(0)
    await frame(loop, vad, S)  # within 600 ms, nothing played yet
    assert turns.cancelled in (0, 1)  # cancelled during STT or the turn
    assert loop.state is State.LISTENING
    await frame(loop)
    turns.speak_s = 0.0
    await frame(loop, vad, E)
    await settle(loop)
    assert turns.got[-1] == "set a timer for ten minutes"
    await loop._cancel_turn()


def with_announcer(loop: VoiceLoop, lines: list[list[str]]) -> list[str]:
    """Feed due lines to the loop; returns what it announced."""
    said: list[str] = []

    def pending() -> list[str]:
        return lines.pop(0) if lines else []

    async def announce(text: str) -> None:
        said.append(text)
        await asyncio.sleep(0.05)

    loop.pending, loop.announce = pending, announce
    loop.cfg.announce_gap_ms = 0.0
    return said


async def test_a_due_timer_is_spoken_when_idle_then_follow_up() -> None:
    loop, *_ = make(FakeSTT())
    said = with_announcer(loop, [["Your pasta timer is done, sir."]])
    await frame(loop)
    await settle(loop)
    assert said == ["Your pasta timer is done, sir."]
    assert loop.state is State.FOLLOW_UP


async def test_a_due_timer_waits_for_a_gap() -> None:
    loop, vad, wake, _, _ = make(FakeSTT("Hey Jarvis, tell me a story."), speak_s=0.2)
    lines = [["Your tea timer is done, sir."]]
    said = with_announcer(loop, lines)
    loop.pending = None  # nothing due while the user talks
    await frame(loop, vad, S)  # the user is speaking
    loop.pending = lambda: lines.pop(0) if lines else []
    await frame(loop)
    assert said == []  # mid-speech: wait
    await frame(loop, wake=wake)
    await frame(loop, vad, E)
    await frame(loop)
    assert said == []  # a reply is running: wait
    await settle(loop)
    await frame(loop)
    await settle(loop)
    assert said == ["Your tea timer is done, sir."]


async def test_quiet_gap_is_required() -> None:
    loop, vad, *_ = make(FakeSTT())
    said = with_announcer(loop, [["Your timer is done, sir."]])
    loop.cfg.announce_gap_ms = 60_000.0
    await frame(loop, vad, S)
    await frame(loop, vad, E)
    await frame(loop)
    assert said == []  # someone spoke a moment ago


async def test_barge_in_cancels_an_announcement() -> None:
    loop, vad, *_ = make(FakeSTT("Hey Jarvis, thanks."))
    said: list[str] = []
    started = asyncio.Event()

    async def announce(text: str) -> None:
        said.append(text)
        started.set()
        await asyncio.sleep(5)

    lines = [["Your timer is done, sir."]]
    loop.pending, loop.announce = (lambda: lines.pop(0) if lines else []), announce
    loop.cfg.announce_gap_ms = 0.0
    await frame(loop)
    await started.wait()
    assert loop.busy
    await frame(loop, vad, S)  # the user talks over it
    assert not loop.busy or loop.task is None or loop.task.cancelled()

"""One voice turn: transcript → router → fast model stream → guard → chunker → TTS → speaker.

- The D50 time block goes in before the user message (core.conversation).
- The guard (core.guard) holds playback, never synthesis, until the opening passes; one retry
  per turn with the prefill; later offending sentences are dropped (D53, on per D54).
- Tool calls go through the dispatcher (one round per turn); the model never executes them.
- The turn is a task: the voice loop cancels it on barge-in, which stops synthesis and output.
- A failure is spoken ("I believe I may be malfunctioning, sir."), never silence.
- Doses and safety limits (D58) and single-answer facts (D60) go to the cloud consultant: the
  cached acknowledgment plays at once, a scrubbed brief is sent, and the answer is spoken as it
  streams once its first sentence shows no decline. On a decline, an error, a timeout or no
  consultant: a dose or safety-limit question gets no number, only "I can't verify that right
  now" and where to check (owner, O48 → D60); a fact question goes to the fast model.

Spans (request ID per turn): route, consult, consult_first_piece, llm_first_token, first_piece,
tts_first_chunk, guard_hold, llm_total, tool:<name>, playout (first audio to the sink → its DAC
time) and gate (end of speech → first audio out, both on the audio clock).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from core.brief import dose_brief, fact_brief
from core.chunker import Segmenter
from core.commands import FLAGGED, NOTHING_TO_FLAG, Flag, parse_flag
from core.conversation import Conversation
from core.guard import GuardConfig, OpeningCheck, Verdict, sentence_offence
from core.interfaces.audio import AudioSink
from core.interfaces.consultant import CloudConsultant
from core.interfaces.dispatch import ToolDispatcher
from core.interfaces.llm import LLMProvider
from core.interfaces.speech import TTS
from core.interfaces.types import (
    AudioFrame,
    ChatMessage,
    GenerationParams,
    LLMChunk,
    ToolCallProposal,
    ToolSpec,
)
from core.reply_rules import refuses, strip_narration, strip_narration_text
from core.router import Route, Router
from core.speech_out import SpeechOut
from core.telemetry import Telemetry, new_request_id, now_ms

MALFUNCTION = "I believe I may be malfunctioning, sir."
TOOL_ACK = "One moment, sir."  # D29 cached acknowledgment; neutral, never a done-claim
# D60 (O48): when the consultant can't answer a dose or safety-limit question, no number is given.
CONSULT_NO_FIGURE = {
    "dose": "I can't verify that right now, sir. Best to check the label or ask a pharmacist.",
    "alcohol": "I can't verify that right now, sir. Best to check the label or ask a pharmacist.",
    "safety-limit": "I can't verify that right now, sir. Best to check the label or the official "
    "guidance.",
}
NO_FIGURE_DEFAULT = CONSULT_NO_FIGURE["dose"]


def say_line(content: str) -> str | None:
    """A tool result's ready-to-speak line (`say`), if it has one (D65)."""
    with contextlib.suppress(ValueError, TypeError, AttributeError):
        data = json.loads(content)
        say = data.get("result", {}).get("say") if data.get("ok") else data.get("say")
        return say if isinstance(say, str) and say.strip() else None
    return None


@dataclass
class TurnResult:
    request_id: str
    transcript: str
    reply: str = ""
    tool_calls: list[ToolCallProposal] = field(default_factory=lambda: [])
    retried: str | None = None  # "refusal" | "action"
    dropped: list[tuple[str, str]] = field(default_factory=lambda: [])  # (sentence, shape)
    first_audio_ms: float | None = None  # DAC time of the first reply sample
    last_audio_ms: float | None = None
    guard_hold_ms: float = 0.0
    cancelled: bool = False
    error: str | None = None
    route: str = "fast"
    consulted: str | None = None  # the consultant's model, when it answered
    consult_fallback: str | None = None  # why the local model answered a consultant question
    category: str | None = None  # the route's category (dose, fact, ...)
    device: str = "desk"  # where the turn came from and its reply goes (D66: desk | phone)
    display: list[str] = field(default_factory=lambda: [])  # full reply text for a screen (D51)


@dataclass
class _Attempt:
    text: str = ""
    calls: tuple[ToolCallProposal, ...] = ()
    retry: str | None = None
    out: SpeechOut | None = None
    narrating: bool = False  # inside a stage direction that started in an earlier piece (O60)


class Orchestrator:
    def __init__(
        self,
        llm: LLMProvider,
        tts: TTS,
        sink: AudioSink,
        dispatcher: ToolDispatcher,
        conversation: Conversation,
        router: Router,
        telemetry: Telemetry,
        *,
        guard: GuardConfig | None = None,
        params: GenerationParams | None = None,
        cached: Callable[[str], AudioFrame | None] | None = None,
        tool_ack: str | None = TOOL_ACK,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        consultant: CloudConsultant | None = None,
        consult_names: Sequence[str] = (),
        consult_cap_usd: float = 0.25,
        transcript_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.llm = llm
        self.tts = tts
        self.sink = sink
        self.dispatcher = dispatcher
        self.conversation = conversation
        self.router = router
        self.telemetry = telemetry
        self.guard = guard or GuardConfig()
        self.params = params or GenerationParams(max_tokens=1024, temperature=0.7)
        self.cached = cached
        self.tool_ack = tool_ack
        self.clock = clock
        self.consultant = consultant
        self.consult_names = tuple(consult_names)
        self.consult_cap_usd = consult_cap_usd
        self.transcript_sink = transcript_sink
        self._active: SpeechOut | None = None
        self._outs: list[SpeechOut] = []
        self._bg: set[asyncio.Task[None]] = set()
        self._warm: asyncio.Task[None] | None = None
        self._last_turn: TurnResult | None = None  # what "flag that" marks (D64)
        self._lock = asyncio.Lock()  # one turn at a time across devices (D66)
        self._max_tier: int | None = None  # the current turn's device trust (D66)

    @property
    def tools(self) -> Sequence[ToolSpec]:
        return self.dispatcher.specs()

    async def run_turn(
        self,
        transcript: str,
        *,
        speech_end_ms: float | None = None,
        sink: AudioSink | None = None,
        device: str = "desk",
        max_tier: int | None = None,
    ) -> TurnResult:
        """One turn. `sink` sends this turn's speech to another device (the phone, D66), so the
        reply goes only where the user spoke; `max_tier` caps the tools that device may use."""
        async with self._lock:
            desk_sink = self.sink
            if sink is not None:
                self.sink = sink
            self._max_tier = max_tier
            try:
                return await self._run_turn(transcript, speech_end_ms, device)
            finally:
                self.sink = desk_sink
                self._max_tier = None

    async def _run_turn(
        self, transcript: str, speech_end_ms: float | None, device: str
    ) -> TurnResult:
        res = TurnResult(new_request_id(), transcript, device=device)
        self._outs = []
        if self._warm is not None and not self._warm.done():
            self._warm.cancel()  # live voice wins over the re-warm
        flag = parse_flag(transcript)
        if flag is not None:
            return await self._flag_turn(res, flag, speech_end_ms)
        route = self.router.route(transcript)
        res.route = route.target
        res.category = route.category
        self.sink.begin()
        earlier = [m.content for m in self.conversation.history if m.role == "user"]
        last = next(
            (m.content for m in reversed(self.conversation.history) if m.role == "assistant"), ""
        )
        msgs = self.conversation.begin_turn(transcript, self.clock())
        spoken: list[str] = []
        ok = False
        try:
            if route.target == "consultant":
                ok = await self._consult_turn(transcript, res, spoken, route, earlier, last)
            else:
                ok = False
            if not ok:
                first = await self._reply(msgs, transcript, res, retry_left=True)
                spoken += first.out.spoken if first.out else []
                if first.calls:
                    await self._tool_round(first, transcript, res, spoken)
                else:
                    res.display.append(self._shown(first.text))
                    self.conversation.add_assistant(" ".join(spoken))
            res.last_audio_ms = await self.sink.drain()
        except asyncio.CancelledError:
            res.cancelled = True
            await self._stop_audio()
            if self._active is not None:
                spoken += [p for p in self._active.spoken if p not in spoken]
            self.conversation.add_assistant(" ".join(spoken) + " [interrupted]")
            raise
        except Exception as e:  # degrade gracefully: say so, never go silent
            res.error = f"{type(e).__name__}: {e}"
            self.telemetry.event("turn_error", error=res.error)
            await self._stop_audio()
            await self._say_malfunction()
        finally:
            res.reply = " ".join(spoken)
            self._finish_spans(res, speech_end_ms)
            self._log_transcript(res, speech_end_ms)
            self._last_turn = res
        trimmed = self.conversation.trim()
        # a turn answered without the fast model (consultant, or no number) left history the
        # llama-server cache hasn't seen: re-warm it, or the next turn pays the prefill (D60)
        if not res.cancelled and (trimmed or (route.target == "consultant" and ok)):
            self._warm = asyncio.create_task(self._rewarm())
        return res

    async def announce(self, text: str) -> None:
        """Speak an unprompted line (a timer, alarm or reminder, D65). The voice loop calls it in
        a gap and cancels it on barge-in. Logged to the transcript; not added to the history."""
        async with self._lock:
            await self._announce(text)

    async def _announce(self, text: str) -> None:
        if self._warm is not None and not self._warm.done():
            self._warm.cancel()
        self.sink.begin()
        out = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
        self._outs = [out]
        if self.transcript_sink is not None:
            with contextlib.suppress(Exception):
                at = self.clock().isoformat(timespec="seconds")
                self.transcript_sink({"kind": "announce", "v": 1, "text": text, "at": at})
        try:
            out.say(text)
            out.release()
            await out.synthesized()
            await self.sink.drain()
        except asyncio.CancelledError:
            await self._stop_audio()
            raise

    async def _flag_turn(
        self, res: TurnResult, flag: Flag, speech_end_ms: float | None
    ) -> TurnResult:
        """ "Flag that": mark the previous turn as bad in the transcript log (D64). No model, no
        history: the conversation carries on as if the command wasn't said."""
        res.route = "command"
        target = self._last_turn
        self.sink.begin()
        line = FLAGGED if target is not None else NOTHING_TO_FLAG
        self.telemetry.event("flag", target=target.request_id if target else None,
                             reason=flag.reason is not None)  # fmt: skip
        if target is not None and self.transcript_sink is not None:
            with contextlib.suppress(Exception):
                self.transcript_sink({
                    "kind": "flag", "v": 1, "at": self.clock().isoformat(timespec="seconds"),
                    "device": res.device,
                    "request_id": res.request_id, "target": target.request_id,
                    "reason": flag.reason, "user": target.transcript, "reply": target.reply,
                    "route": target.route, "category": target.category,
                    "tool_calls": [{"name": c.name, "arguments": c.arguments}
                                   for c in target.tool_calls],
                })  # fmt: skip
        out = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
        self._outs = [out]
        try:
            out.say(line)
            out.release()
            await out.synthesized()
            res.last_audio_ms = await self.sink.drain()
        except asyncio.CancelledError:
            res.cancelled = True
            await self._stop_audio()
            raise
        finally:
            res.reply = line
            res.display.append(line)
            self._finish_spans(res, speech_end_ms)
        return res

    def _log_transcript(self, res: TurnResult, speech_end_ms: float | None) -> None:
        """One record per turn for the local conversation log (owner, 2026-12-03: kept on this
        PC under JARVIS_DATA_DIR, the start of Phase 2's conversation log). Schema v1."""
        if self.transcript_sink is None:
            return
        gate = None
        if res.first_audio_ms is not None and speech_end_ms is not None:
            gate = round(res.first_audio_ms - speech_end_ms, 1)
        with contextlib.suppress(Exception):  # logging never breaks a turn
            self.transcript_sink({
                "kind": "turn", "v": 1, "at": self.clock().isoformat(timespec="seconds"),
                "request_id": res.request_id, "user": res.transcript, "reply": res.reply,
                "route": res.route, "category": res.category, "consulted": res.consulted,
                "consult_fallback": res.consult_fallback,
                "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in res.tool_calls],
                "retried": res.retried, "dropped": [list(d) for d in res.dropped],
                "cancelled": res.cancelled, "error": res.error, "gate_ms": gate,
                "device": res.device,
            })  # fmt: skip

    async def _rewarm(self) -> None:
        """After a trim or a consulted turn, cache the new prefix while nobody is talking
        (one-token request)."""
        t0 = now_ms()
        msgs = [*self.conversation.messages(), ChatMessage(role="user", content=".")]
        with contextlib.suppress(Exception):
            async for _ in self.llm.stream_chat(
                msgs, tools=self.tools, params=GenerationParams(max_tokens=1)
            ):
                pass
        self.telemetry.record("prefix_rewarm", t0, now_ms())

    # --- one model reply, guarded -------------------------------------------------------------

    async def _reply(
        self, msgs: list[ChatMessage], prompt: str, res: TurnResult, *, retry_left: bool
    ) -> _Attempt:
        a = await self._attempt(msgs, prompt, res, is_retry=False, retry_left=retry_left)
        if a.retry is None:
            return a
        res.retried = a.retry
        self.telemetry.event("guard_retry", kind=a.retry)
        return await self._attempt(msgs, prompt, res, is_retry=True, retry_left=False)

    def _shown(self, text: str) -> str:
        """The reply as a screen shows it: stage directions removed when the guard is on (O60)."""
        return strip_narration_text(text) if self.guard.actions else text

    async def _attempt(
        self,
        msgs: list[ChatMessage],
        prompt: str,
        res: TurnResult,
        *,
        is_retry: bool,
        retry_left: bool,
    ) -> _Attempt:
        cfg = self.guard
        out = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
        self._outs.append(out)
        a = _Attempt(out=out)
        check = OpeningCheck(cfg, prompt, is_retry=is_retry)
        seg = Segmenter()
        pieces: list[str] = []  # pieces said before the verdict (to redo on DROP_OPENING)
        if is_retry:
            msgs = [*msgs, ChatMessage(role="assistant", content=cfg.prefill)]
            out.say(cfg.prefill)
        t0 = now_ms()
        first_token: float | None = None
        echo = cfg.prefill if is_retry else ""
        stream: AsyncIterator[LLMChunk] = self.llm.stream_chat(
            msgs, tools=self.tools, params=self.params
        )

        def say(piece: str) -> None:
            in_opening = check.opening is None or piece in check.opening
            if cfg.actions:  # stage directions are never spoken (O60), opening included
                kept, a.narrating = strip_narration(piece, a.narrating)
                if kept != piece.strip():
                    res.dropped.append((piece, "narration"))
                    self.telemetry.event("guard_drop", shape="narration", chars=len(piece))
                if not kept:
                    return
                piece = kept
            if not in_opening and (k := sentence_offence(piece, actions=cfg.actions)):
                res.dropped.append((piece, k))
                self.telemetry.event("guard_drop", shape=k, chars=len(piece))
                return
            cur = a.out
            assert cur is not None
            if not cur.released:
                pieces.append(piece)
            cur.say(piece)

        def decide(ended: bool) -> bool:
            """Apply the opening verdict; True if the attempt must stop for a retry."""
            if a.out is None or a.out.released:
                return False
            v = check.verdict(ended=ended, tool_calls=bool(a.calls), retry_left=retry_left)
            if v is Verdict.WAIT:
                return False
            self.telemetry.event("guard_verdict", verdict=v.value, retry=is_retry)
            if v in (Verdict.RETRY_REFUSAL, Verdict.RETRY_ACTION):
                a.retry = "refusal" if v is Verdict.RETRY_REFUSAL else "action"
                return True
            if v is Verdict.DROP_OPENING:
                self._redo_without_opening(a, check.opening or "", pieces, res, is_retry)
            self._release(a.out, res)
            return False

        try:
            async for chunk in stream:
                if first_token is None and (chunk.text_delta or chunk.tool_calls):
                    first_token = now_ms()
                    self.telemetry.record("llm_first_token", t0, first_token, retry=is_retry)
                if chunk.tool_call_started and self._ack_tool_call(a, is_retry, res):
                    continue
                if chunk.tool_calls:
                    a.calls = chunk.tool_calls
                if not chunk.text_delta:
                    continue
                delta = chunk.text_delta
                if echo:  # llama-server may echo the prefill: never say it twice
                    n = min(len(echo), len(delta))
                    if delta[:n] == echo[:n]:
                        echo, delta = echo[n:], delta[n:]
                    else:
                        echo = ""
                    if not delta:
                        continue
                a.text += delta
                check.feed(delta)
                for piece in seg.feed(delta):
                    if not pieces and a.out is out and not out.released:
                        self.telemetry.record("first_piece", t0, now_ms(), retry=is_retry)
                    say(piece)
                if decide(ended=False):
                    break
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()
        self.telemetry.record("llm_total", t0, now_ms(), chars=len(a.text), retry=is_retry)
        if a.retry is None:
            for piece in seg.flush():
                say(piece)
            decide(ended=True)
        final = a.out
        assert final is not None
        if a.retry is not None:
            await final.cancel()
            return a
        self._release(final, res)
        await final.synthesized()
        return a

    def _ack_tool_call(self, a: _Attempt, is_retry: bool, res: TurnResult) -> bool:
        """A reply that opens with a tool call: say the cached acknowledgment now (D29), so the
        user hears JARVIS while the call is written and run. Only on a silent first attempt."""
        out = a.out
        if self.tool_ack is None or is_retry or out is None or a.text.strip() or out.released:
            return False
        if self.cached is None or self.cached(self.tool_ack) is None:
            return False
        out.say(self.tool_ack)
        self._release(out, res)
        a.text = self.tool_ack
        self.telemetry.event("tool_ack")
        return True

    def _redo_without_opening(
        self, a: _Attempt, opening: str, pieces: list[str], res: TurnResult, is_retry: bool
    ) -> None:
        """Replace the held audio with the same pieces minus the opening sentence."""
        old = a.out
        assert old is not None
        res.dropped.append((opening, "opening"))
        self.telemetry.event("guard_drop", shape="opening", chars=len(opening))
        task = asyncio.create_task(old.cancel())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        new = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
        self._outs.append(new)
        if is_retry:
            new.say(self.guard.prefill)
        for p in pieces:
            if p not in opening:
                new.say(p)
        a.out = new

    def _release(self, out: SpeechOut | None, res: TurnResult) -> None:
        if out is None or out.released:
            return
        out.release()
        ready = out.first_audio_ready_ms
        hold = max(0.0, (out.release_ms or 0.0) - ready) if ready is not None else 0.0
        res.guard_hold_ms += hold
        if out.release_ms is not None:
            self.telemetry.record("guard_hold", out.release_ms - hold, out.release_ms)

    # --- cloud consultant (D58) ---------------------------------------------------------------

    async def _consult_turn(
        self,
        prompt: str,
        res: TurnResult,
        spoken: list[str],
        route: Route,
        earlier: list[str],
        last: str,
    ) -> bool:
        """Say the acknowledgment, then the consultant's answer. True if the turn is answered
        (by the consultant, or with the no-number line for a dose question); False if the fast
        model must answer (a fact the consultant couldn't give)."""
        out = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
        self._outs.append(out)
        out.say(self.tool_ack or TOOL_ACK)  # heard at once while the consultant works
        self._release(out, res)
        ok = await self._consult(prompt, res, out, route, earlier, last)
        if not ok and route.category != "fact":
            out.say(CONSULT_NO_FIGURE.get(route.category or "", NO_FIGURE_DEFAULT))
            ok = True
        await out.synthesized()
        spoken += out.spoken
        if ok:
            self.conversation.add_assistant(" ".join(out.spoken))
        return ok

    async def _consult(
        self,
        prompt: str,
        res: TurnResult,
        out: SpeechOut,
        route: Route,
        earlier: list[str],
        last: str,
    ) -> bool:
        if self.consultant is None:
            res.consult_fallback = "no consultant configured"
            self.telemetry.event("consult_fallback", reason=res.consult_fallback)
            return False
        make_brief = fact_brief if route.category == "fact" else dose_brief
        parts = make_brief(
            prompt, earlier_user=earlier, last_reply=last, names=self.consult_names,
            max_cost_usd=self.consult_cap_usd,
        )  # fmt: skip
        t0 = now_ms()
        seg = Segmenter()
        held: list[str] = []
        st = {"checked": False, "declined": False}

        def emit(piece: str, *, end: bool = False) -> None:
            if st["declined"]:
                return
            if st["checked"]:
                out.say(piece)
                return
            if piece:
                held.append(piece)
            text = " ".join(held).rstrip()
            if not text or (not end and text[-1] not in ".!?"):
                return  # hold until the first sentence is complete
            st["checked"] = True
            if refuses(text):
                st["declined"] = True
                return
            for p in held:
                out.say(p)
            self.telemetry.record("consult_first_piece", t0, now_ms())

        def on_text(delta: str) -> None:
            for piece in seg.feed(delta):
                emit(piece)

        try:
            r = await self.consultant.consult(parts.brief, on_text=on_text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # offline, timeout, cap: the local model answers instead
            res.consult_fallback = f"{type(e).__name__}: {e}"
            self.telemetry.record("consult", t0, now_ms(), ok=False, error=res.consult_fallback,
                                  category=route.category, removed=parts.removed)  # fmt: skip
            return False
        if not r.declined:  # a refusal stop: nothing held back is said
            for piece in seg.flush():
                emit(piece)
            emit("", end=True)
        declined = r.declined or st["declined"]
        self.telemetry.record(
            "consult", t0, now_ms(), ok=not declined, model=r.model, cost_usd=round(r.cost_usd, 6),
            category=route.category, removed=parts.removed, first_text_ms=r.first_text_ms,
            declined=declined,
        )  # fmt: skip
        if declined or not r.content.text.strip():
            res.consult_fallback = "declined" if declined else "empty answer"
            return False
        res.consulted = r.model
        res.display.append(r.content.text)
        return True

    # --- tools --------------------------------------------------------------------------------

    async def _tool_round(
        self, first: _Attempt, prompt: str, res: TurnResult, spoken: list[str]
    ) -> None:
        res.tool_calls = list(first.calls)
        self.conversation.add_assistant(" ".join(spoken), first.calls)
        says: list[str | None] = []
        for call in first.calls:
            t0 = now_ms()
            result = await self.dispatcher.execute(
                call, request_id=res.request_id, max_tier=self._max_tier
            )
            self.telemetry.record(f"tool:{call.name}", t0, now_ms(), ok=result.ok)
            self.conversation.add_tool_result(result)
            says.append(say_line(result.content))
        if says and all(says):  # D65: the tools' own lines, spoken as is (no paraphrase)
            out = self._active = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
            self._outs.append(out)
            for line in says:
                out.say(str(line))
            out.release()
            await out.synthesized()
            self.telemetry.event("tool_say", tools=",".join(c.name for c in first.calls))
            res.display.extend(str(x) for x in says)
            spoken += out.spoken
            self.conversation.add_assistant(" ".join(out.spoken))
            return
        second = await self._reply(
            self.conversation.messages(), prompt, res, retry_left=res.retried is None
        )
        if second.calls:  # one tool round per turn
            self.telemetry.event("tool_round_limit", proposed=len(second.calls))
        said = second.out.spoken if second.out else []
        res.display.append(self._shown(second.text))
        spoken += said
        self.conversation.add_assistant(" ".join(said))

    # --- audio helpers ------------------------------------------------------------------------

    async def _stop_audio(self) -> None:
        if self._active is not None:
            await self._active.cancel()
        self.sink.stop()
        await self.tts.cancel()

    async def _say_malfunction(self) -> None:
        with contextlib.suppress(Exception):
            out = SpeechOut(self.tts, self.sink, self.telemetry, self.cached)
            out.say(MALFUNCTION)
            out.release()
            await out.synthesized()
            await self.sink.drain()

    def _finish_spans(self, res: TurnResult, speech_end_ms: float | None) -> None:
        res.first_audio_ms = self.sink.first_sample_ms
        to_sink = [o.first_to_sink_ms for o in self._outs if o.first_to_sink_ms is not None]
        if res.first_audio_ms is not None and to_sink and res.first_audio_ms >= min(to_sink):
            self.telemetry.record("playout", min(to_sink), res.first_audio_ms)
        if speech_end_ms is not None and res.first_audio_ms is not None:
            self.telemetry.record(
                "gate", speech_end_ms, res.first_audio_ms, clock="audio", retried=res.retried
            )

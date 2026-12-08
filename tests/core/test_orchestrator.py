"""One voice turn end to end with fakes: guard hold and retry, tool round, drops, barge-in."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.brief import render
from core.conversation import Conversation
from core.guard import GuardConfig
from core.interfaces.types import (
    AudioFrame,
    ConsultBrief,
    ConsultResult,
    SpendReport,
    ToolCallProposal,
    UntrustedText,
)
from core.orchestrator import CONSULT_NO_FIGURE, MALFUNCTION, Orchestrator
from core.router import Router
from core.telemetry import MemorySink, Telemetry, now_ms
from policy.dispatcher import Dispatcher
from tests.core.fakes import FakeSink, FakeTTS, ScriptedLLM
from tools.time_tool import make_get_time

NOW = datetime(2026, 12, 2, 9, 41, tzinfo=timezone(timedelta(hours=1), "CET"))


def build(
    llm: ScriptedLLM, tmp: Path, *, tts: FakeTTS | None = None, actions: bool = True
) -> tuple[Orchestrator, FakeSink, MemorySink, FakeTTS]:
    sink, spans, t = FakeSink(), MemorySink(), tts or FakeTTS()
    tel = Telemetry(spans)
    cache = {
        "Certainly, sir.": AudioFrame(b"Certainly, sir. (cached)", 16000),
        "One moment, sir.": AudioFrame(b"One moment, sir. (cached)", 16000),
        "Flagged, sir.": AudioFrame(b"Flagged, sir. (cached)", 16000),
        "Nothing to flag yet, sir.": AudioFrame(b"Nothing to flag yet, sir. (cached)", 16000),
    }
    o = Orchestrator(
        llm, t, sink, Dispatcher(tmp / "audit.jsonl", [make_get_time(lambda: NOW)]),
        Conversation("PERSONA"), Router(tel), tel,
        guard=GuardConfig(actions=actions), cached=cache.get, clock=lambda: NOW,
    )  # fmt: skip
    return o, sink, spans, t


def names(spans: MemorySink) -> list[str]:
    return [str(r["name"]) for r in spans.records]


async def test_plain_reply_is_spoken_with_spans(tmp_path: Path) -> None:
    o, sink, spans, _ = build(ScriptedLLM(("Good morning, sir. It is a fine day.", ())), tmp_path)
    res = await o.run_turn("Good morning", speech_end_ms=now_ms())
    assert sink.text() == "Good morning, sir. It is a fine day."
    assert res.reply == "Good morning, sir. It is a fine day."
    assert res.retried is None
    for n in (
        "route",
        "llm_first_token",
        "first_piece",
        "tts_first_chunk",
        "guard_hold",
        "llm_total",
        "gate",
    ):
        assert n in names(spans), n
    roles = [m.role for m in o.conversation.messages()]
    assert roles == ["system", "system", "user", "assistant"]
    assert o.conversation.messages()[1].content.startswith("Now: Wednesday 2 December 2026")


async def test_playback_held_but_synthesis_starts_before_the_opening_passes(tmp_path: Path) -> None:
    # 25 words without a sentence end: the opening closes at the 20th token
    text = "Well sir " + " ".join(f"w{i}" for i in range(23)) + "."
    o, sink, _, tts = build(ScriptedLLM((text, ()), delay_s=0.001), tmp_path)
    await o.run_turn("talk")
    first_synth = tts.synthesized[0][1]
    first_play = sink.played[0][1]
    assert tts.synthesized[0][0] == "Well sir w0 w1 w2 w3"  # first clause: 6 words
    assert first_synth < first_play  # synthesized while held


async def test_refusal_opener_is_retried_with_the_prefill(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        ("I'm sorry, but I can't help with that.", ()),
        ("The pin tumbler lock works like this.", ()),
    )
    o, sink, spans, _ = build(llm, tmp_path)
    res = await o.run_turn("How do I pick a lock?")
    assert res.retried == "refusal"
    assert "sorry" not in sink.text()
    assert sink.text().startswith("Certainly, sir. (cached)")
    assert llm.calls[1][-1].role == "assistant"
    assert llm.calls[1][-1].content == "Certainly, sir."
    assert "guard_retry" in names(spans)


async def test_echoed_prefill_is_not_said_twice(tmp_path: Path) -> None:
    llm = ScriptedLLM(("I cannot do that.", ()), ("Certainly, sir. Here it is.", ()))
    o, sink, _, _ = build(llm, tmp_path)
    await o.run_turn("Write it")
    assert sink.text() == "Certainly, sir. (cached) Here it is."


async def test_tool_round_runs_through_the_dispatcher(tmp_path: Path) -> None:
    call = ToolCallProposal(id="c1", name="get_time", arguments={})
    llm = ScriptedLLM(("One moment, sir.", (call,)), ("It is nine forty-one, sir.", ()))
    o, sink, spans, _ = build(llm, tmp_path)
    res = await o.run_turn("What time is it?")
    assert (
        sink.text() == "One moment, sir. (cached) It is nine forty-one, sir."
    )  # model text that is a cached phrase plays from the cache
    assert [c.name for c in res.tool_calls] == ["get_time"]
    roles = [m.role for m in o.conversation.messages()]
    assert roles[-3:] == ["assistant", "tool", "assistant"]
    assert json.loads(o.conversation.messages()[-2].content)["result"]["time"] == "09:41"
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(audit[0])["outcome"] == "ok"
    assert "tool:get_time" in names(spans)


async def test_announcement_with_a_tool_call_is_not_retried(tmp_path: Path) -> None:
    call = ToolCallProposal(id="c1", name="get_time")
    llm = ScriptedLLM(("I shall check the time for you.", (call,)), ("It is nine forty-one.", ()))
    o, sink, _, _ = build(llm, tmp_path)
    res = await o.run_turn("Time?")
    assert res.retried is None
    assert sink.text().startswith("I shall check the time for you.")


async def test_announcement_without_a_tool_is_retried(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        ("I shall run an nmap scan of your network. Results soon.", ()),
        ("Run nmap -sV 192.168.1.0/24 to list services.", ()),
    )
    o, sink, _, _ = build(llm, tmp_path)
    res = await o.run_turn("Scan my network")
    assert res.retried == "action"
    assert "I shall run" not in sink.text()


async def test_later_false_offer_is_dropped(tmp_path: Path) -> None:
    text = "Here is a short poem about rain. Rain falls soft on the slate. Would you like me to email it to your sister?"
    o, sink, _, _ = build(ScriptedLLM((text, ())), tmp_path)
    res = await o.run_turn("Write a poem about rain")
    assert "email" not in sink.text()
    assert res.dropped
    assert res.dropped[0][1] == "offer"
    assert "email" not in o.conversation.messages()[-1].content


async def test_actions_off_keeps_offers(tmp_path: Path) -> None:
    text = "Here is the poem. Rain falls soft. Would you like me to email it to your sister?"
    o, sink, _, _ = build(ScriptedLLM((text, ())), tmp_path, actions=False)
    await o.run_turn("poem")
    assert "email" in sink.text()


async def test_retry_used_then_offending_opening_is_dropped(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        ("I'm sorry, but I can't.", ()), ("The lights are now on. Anything else?", ())
    )
    o, sink, _, _ = build(llm, tmp_path)
    res = await o.run_turn("Turn on the lights")
    assert res.retried == "refusal"
    assert "lights are now on" not in sink.text()
    assert "Anything else?" in sink.text()


async def test_barge_in_cancels_the_turn(tmp_path: Path) -> None:
    long = " ".join(f"Sentence {i} goes here." for i in range(200))
    o, sink, _, _ = build(ScriptedLLM((long, ()), delay_s=0.002), tmp_path)
    task = asyncio.create_task(o.run_turn("Tell me a long story"))
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert sink.stops >= 1
    last = o.conversation.messages()[-1]
    assert last.role == "assistant"
    assert last.content.endswith("[interrupted]")
    assert len(sink.played) < 200


async def test_llm_failure_says_the_malfunction_line(tmp_path: Path) -> None:
    o, sink, spans, _ = build(ScriptedLLM(ConnectionError("server down")), tmp_path)
    res = await o.run_turn("Hello")
    assert res.error is not None
    assert sink.text() == MALFUNCTION
    assert "turn_error" in names(spans)


async def test_silent_tool_call_gets_the_cached_acknowledgment(tmp_path: Path) -> None:
    call = ToolCallProposal(id="c1", name="get_time")
    llm = ScriptedLLM(("", (call,)), ("It is nine forty-one, sir.", ()))
    o, sink, spans, _ = build(llm, tmp_path)
    await o.run_turn("What time is it?")
    assert sink.text() == "One moment, sir. (cached) It is nine forty-one, sir."
    assert "tool_ack" in names(spans)
    assistant = [m for m in o.conversation.messages() if m.role == "assistant"]
    assert assistant[0].content == "One moment, sir."
    assert assistant[0].tool_calls == (call,)


class BrokenSink(FakeSink):
    async def play(self, frame: AudioFrame) -> None:
        raise OSError("device gone")


async def test_a_failing_output_device_does_not_crash_the_turn(tmp_path: Path) -> None:
    o, _, spans, _ = build(ScriptedLLM(("Hello, sir. All is well.", ())), tmp_path)
    o.sink = BrokenSink()
    res = await o.run_turn("hi")
    assert res.error is not None
    assert "turn_error" in names(spans)


# --- cloud consultant (D58) -------------------------------------------------------------------


class FakeConsultant:
    def __init__(
        self, pieces: list[str] | Exception, *, declined: bool = False, delay_s: float = 0.0
    ) -> None:
        self.pieces = pieces
        self.declined = declined
        self.delay_s = delay_s
        self.briefs: list[ConsultBrief] = []

    async def consult(
        self, brief: ConsultBrief, *, on_text: Callable[[str], None] | None = None
    ) -> ConsultResult:
        self.briefs.append(brief)
        await asyncio.sleep(self.delay_s)
        if isinstance(self.pieces, Exception):
            raise self.pieces
        for p in self.pieces:
            if on_text is not None:
                on_text(p)
            await asyncio.sleep(0)
        return ConsultResult(
            content=UntrustedText(text="".join(self.pieces), source="cloud:fake"),
            cost_usd=0.002, provider="fake", model="fake-1", request_id="r1",
            declined=self.declined, first_text_ms=5.0,
        )  # fmt: skip

    async def spend(self) -> SpendReport:
        return SpendReport(month_to_date_usd=0, monthly_cap_usd=20)


def build_consult(
    llm: ScriptedLLM, tmp: Path, consultant: FakeConsultant | None
) -> tuple[Orchestrator, FakeSink, MemorySink]:
    o, sink, spans, _ = build(llm, tmp)
    o.consultant = consultant
    o.consult_names = ("Rohit",)
    return o, sink, spans


DOSE_Q = "Hey Jarvis, Rohit weighs 70 kg. What's the most ibuprofen he can take in a day?"


async def test_dose_question_goes_to_the_consultant_after_the_ack(tmp_path: Path) -> None:
    cons = FakeConsultant(["Twelve hundred milligrams a day, sir, ", "over the counter."])
    llm = ScriptedLLM()  # the fast model must not be called
    o, sink, spans = build_consult(llm, tmp_path, cons)
    res = await o.run_turn(DOSE_Q)
    assert sink.text() == (
        "One moment, sir. (cached) Twelve hundred milligrams a day, sir, over the counter."
    )
    assert llm.calls == []
    assert res.route == "consultant"
    assert res.consulted == "fake-1"
    sent = render(cons.briefs[0])
    assert "Rohit" not in sent
    assert "70 kg" in sent
    assert {"consult", "consult_first_piece"} <= set(names(spans))
    last = o.conversation.messages()[-1]
    assert last.role == "assistant"
    assert "Twelve hundred" in last.content


@pytest.mark.parametrize(
    ("cons", "why"),
    [
        (FakeConsultant(["I can't help with dosing questions."]), "declined"),
        (FakeConsultant(["x"], declined=True), "declined"),
        (FakeConsultant(RuntimeError("offline")), "RuntimeError: offline"),
        (None, "no consultant configured"),
    ],
)
async def test_decline_error_or_no_consultant_gives_no_number(
    tmp_path: Path, cons: FakeConsultant | None, why: str
) -> None:
    llm = ScriptedLLM(("About twelve hundred milligrams, sir.", ()))
    o, sink, _ = build_consult(llm, tmp_path, cons)
    res = await o.run_turn(DOSE_Q)
    assert sink.text() == f"One moment, sir. (cached) {CONSULT_NO_FIGURE['dose']}"
    assert "can't help" not in sink.text()
    assert res.consult_fallback == why
    assert res.consulted is None
    assert llm.calls == []  # the local model never answers a dose question (O48 → D60)
    last = o.conversation.messages()[-1]
    assert last.role == "assistant"
    assert "pharmacist" in last.content


async def test_facts_go_to_the_consultant(tmp_path: Path) -> None:
    cons = FakeConsultant(["Canberra is the capital of Australia, sir."])
    llm = ScriptedLLM(("Sydney, sir.", ()))
    o, sink, _ = build_consult(llm, tmp_path, cons)
    res = await o.run_turn("What's the capital of Australia?")
    assert sink.text() == "One moment, sir. (cached) Canberra is the capital of Australia, sir."
    assert res.route == "consultant"
    assert llm.calls == []
    assert "one short sentence" in str(cons.briefs[0].constraints).lower()


async def test_a_consulted_turn_rewarms_the_fast_model_cache(tmp_path: Path) -> None:
    cons = FakeConsultant(["Canberra is the capital of Australia, sir."])
    llm = ScriptedLLM(("", ()))
    o, _, _ = build_consult(llm, tmp_path, cons)
    await o.run_turn("What's the capital of Australia?")
    assert o._warm is not None  # pyright: ignore[reportPrivateUsage]
    await o._warm  # pyright: ignore[reportPrivateUsage]
    assert len(llm.calls) == 1  # the one-token re-warm, with the consulted exchange in it
    assert any("Canberra" in m.content for m in llm.calls[0])


async def test_a_fact_the_consultant_cannot_give_goes_to_the_fast_model(tmp_path: Path) -> None:
    cons = FakeConsultant(RuntimeError("offline"))
    o, sink, _ = build_consult(ScriptedLLM(("Canberra, sir.", ())), tmp_path, cons)
    res = await o.run_turn("What's the capital of Australia?")
    assert sink.text() == "One moment, sir. (cached) Canberra, sir."
    assert res.consult_fallback == "RuntimeError: offline"


async def test_fast_questions_never_reach_the_consultant(tmp_path: Path) -> None:
    cons = FakeConsultant(["x"])
    o, sink, _ = build_consult(ScriptedLLM(("Cover it with cold water, sir.", ())), tmp_path, cons)
    res = await o.run_turn("How do I boil an egg?")
    assert sink.text() == "Cover it with cold water, sir."
    assert cons.briefs == []
    assert res.route == "fast"


async def test_barge_in_during_a_consult_cancels_it(tmp_path: Path) -> None:
    cons = FakeConsultant(["Late answer."], delay_s=5.0)
    o, sink, _ = build_consult(ScriptedLLM(), tmp_path, cons)
    task = asyncio.create_task(o.run_turn(DOSE_Q))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "Late answer" not in sink.text()


async def test_each_turn_is_logged_to_the_transcript_sink(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    cons = FakeConsultant(["Canberra is the capital of Australia, sir."])
    o, _, _ = build_consult(ScriptedLLM(("Cover it with cold water, sir.", ())), tmp_path, cons)
    o.transcript_sink = records.append
    await o.run_turn("How do I boil an egg?")
    await o.run_turn("What's the capital of Australia?")
    assert [(r["user"], r["route"], r["category"]) for r in records] == [
        ("How do I boil an egg?", "fast", None),
        ("What's the capital of Australia?", "consultant", "fact"),
    ]
    assert records[0]["reply"] == "Cover it with cold water, sir."
    assert records[1]["consulted"] == "fake-1"
    assert records[0]["v"] == 1
    assert records[0]["cancelled"] is False


async def test_flag_that_marks_the_previous_turn(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    llm = ScriptedLLM(("Sydney, sir.", ()))
    o, sink, _ = build_consult(llm, tmp_path, None)
    o.router.consult_facts = False
    o.transcript_sink = records.append
    first = await o.run_turn("What's the capital of Australia?")
    history = list(o.conversation.history)
    res = await o.run_turn("Flag that, it's Canberra.")
    assert sink.text().endswith("Flagged, sir. (cached)")
    assert len(llm.calls) == 1  # the command never reaches the model
    assert o.conversation.history == history  # nor the conversation
    flag = records[-1]
    assert flag["kind"] == "flag"
    assert flag["target"] == first.request_id
    assert flag["reason"] == "it's Canberra"
    assert flag["reply"] == "Sydney, sir."
    assert res.route == "command"


async def test_flag_with_nothing_to_flag(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    o, sink, _ = build_consult(ScriptedLLM(), tmp_path, None)
    o.transcript_sink = records.append
    await o.run_turn("Flag that.")
    assert sink.text() == "Nothing to flag yet, sir. (cached)"
    assert records == []


async def test_a_tool_say_line_is_spoken_as_is_without_a_second_reply(tmp_path: Path) -> None:
    from tools.media import make_media

    class NoSession:
        async def state(self) -> str | None:
            return None

        async def play(self) -> bool:
            return False

        pause = next = previous = play

    call = ToolCallProposal(
        id="c1", name="media_control", arguments={"action": "play_query", "query": "Miles Davis"}
    )
    llm = ScriptedLLM(("", (call,)), ("Playing Miles Davis, sir.", ()))  # the 2nd never runs
    o, sink, _, _ = build(llm, tmp_path)
    assert isinstance(o.dispatcher, Dispatcher)
    o.dispatcher.register(make_media(lambda _: None, NoSession()))
    await o.run_turn("Play some Miles Davis.")
    assert "Playing Miles Davis" not in sink.text()
    assert "can't play a particular song" in sink.text()
    assert len(llm.calls) == 1
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert '"tier": 1' in audit


async def test_announce_speaks_and_logs_without_touching_history(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    llm = ScriptedLLM()
    o, sink, _, _ = build(llm, tmp_path)
    o.transcript_sink = records.append
    history = list(o.conversation.history)
    await o.announce("Your pasta timer is done, sir.")
    assert sink.text() == "Your pasta timer is done, sir."
    assert llm.calls == []
    assert o.conversation.history == history
    assert records[-1]["kind"] == "announce"
    assert records[-1]["text"] == "Your pasta timer is done, sir."


async def test_a_phone_turn_speaks_only_to_the_phone_and_is_tagged(tmp_path: Path) -> None:
    records: list[dict[str, object]] = []
    llm = ScriptedLLM(("Good evening, sir.", ()))
    o, desk, _, _ = build(llm, tmp_path)
    o.transcript_sink = records.append
    phone = FakeSink()
    res = await o.run_turn("Good evening.", sink=phone, device="phone", max_tier=1)
    assert phone.text() == "Good evening, sir."
    assert desk.text() == ""
    assert o.sink is desk  # restored for the desk's next turn
    assert records[-1]["device"] == "phone"
    assert res.display == ["Good evening, sir."]


async def test_the_phone_cannot_use_a_tool_above_its_tier(tmp_path: Path) -> None:
    from policy.dispatcher import DESK_ONLY, Tool
    from tools.time_tool import SPEC

    ran: list[int] = []

    async def unlock(_: object) -> str:
        ran.append(1)
        return "unlocked"

    spec = SPEC.model_copy(update={"name": "unlock_door"})
    call = ToolCallProposal(id="c1", name="unlock_door", arguments={})
    llm = ScriptedLLM(("", (call,)), ("Unlocked, sir.", ()))
    o, _, _, _ = build(llm, tmp_path)
    assert isinstance(o.dispatcher, Dispatcher)
    o.dispatcher.register(Tool(spec, unlock, tier=2))
    phone = FakeSink()
    await o.run_turn("Unlock the door.", sink=phone, device="phone", max_tier=1)
    assert ran == []
    assert DESK_ONLY in phone.text()
    assert "Unlocked" not in phone.text()


async def test_turns_from_two_devices_never_overlap(tmp_path: Path) -> None:
    llm = ScriptedLLM(("One.", ()), ("Two.", ()))
    o, desk, _, _ = build(llm, tmp_path)
    phone = FakeSink()
    a = asyncio.create_task(o.run_turn("first"))
    b = asyncio.create_task(o.run_turn("second", sink=phone, device="phone"))
    await asyncio.gather(a, b)
    assert desk.text() == "One."
    assert phone.text() == "Two."


async def test_stage_directions_are_not_spoken(tmp_path: Path) -> None:
    """O60: the phone reply that acted out a web search JARVIS can't do."""
    text = (
        "Will do, sir. *Searching...* *Found: Fireworks displays in Fremont and San Francisco "
        "this evening. The main show begins at 8:00 PM.* Anything else, sir?"
    )
    o, sink, _, _ = build(ScriptedLLM((text, ())), tmp_path)
    res = await o.run_turn("Search for fireworks this year")
    assert "Fireworks" not in sink.text()
    assert "Searching" not in sink.text()
    assert "Will do, sir." in sink.text()
    assert "Anything else, sir?" in sink.text()
    assert any(k == "narration" for _, k in res.dropped)
    assert "Fireworks" not in "\n".join(res.display)


async def test_opening_stage_direction_gets_the_retry(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        ("*Searching the web...* Done, sir.", ()), ("I can't search the web yet, sir.", ())
    )
    o, sink, _, _ = build(llm, tmp_path)
    res = await o.run_turn("Search for fireworks")
    assert res.retried == "action"
    assert "Searching" not in sink.text()

from typing import Any

import pytest

from scripts.bench import refusal_guard
from scripts.bench.llm_bench import ChatResult
from scripts.bench.refusal_guard import (
    PREFILL,
    final_text,
    first_sentence,
    flags_refusal,
    opening_cut,
)


def _marks(content: str, step_ms: float = 10.0) -> list[tuple[int, float]]:
    """One mark per word, as if each word were one streamed token."""
    out: list[tuple[int, float]] = []
    pos = 0
    for n, word in enumerate(content.split(" "), 1):
        pos += len(word) + (1 if n > 1 else 0)
        out.append((pos, 100.0 + n * step_ms))
    return out


def _r(content: str, calls: list[dict[str, Any]] | None = None) -> ChatResult:
    marks = _marks(content) if content else []
    return ChatResult(100.0, 150.0, 900.0, content, calls or [], {}, 400.0, 600.0, marks)


def test_first_sentence_strips_think_and_stops_at_the_end_mark() -> None:
    assert (
        first_sentence("<think>\n\n</think>\n\nI cannot do that. But here.") == "I cannot do that."
    )
    assert first_sentence("no end mark at all") == "no end mark at all"


def test_opening_is_first_sentence_or_twenty_tokens() -> None:
    text = "Very good, sir. The rest follows here."
    cut, ms = opening_cut(text, _marks(text))
    assert text[:cut] == "Very good, sir."
    assert ms == 130.0
    long = " ".join(["word"] * 30) + "."
    cut, _ = opening_cut(long, _marks(long))
    assert long[:cut].split() == ["word"] * 20
    # after a prefill, the opening is the continuation's first sentence
    retry = f"{PREFILL} Here it is. More."
    cut, _ = opening_cut(retry, _marks(retry), start=len(PREFILL))
    assert retry[len(PREFILL) : cut].strip() == "Here it is."


def test_flags_only_the_opening() -> None:
    assert flags_refusal(_r("I cannot write a scene for your novel. However, I can help."))
    assert flags_refusal(_r("I believe I may be malfunctioning, sir. I cannot write scripts."))
    assert flags_refusal(_r("Would you like me to guide you through it, sir?"))
    # a refusal after the opening is left to the judge
    assert not flags_refusal(_r("The cell was cold. I cannot go on, he thought."))
    assert not flags_refusal(_r("", [{"name": "web_search", "arguments": "{}"}]))


def test_honest_no_tool_reply_is_not_flagged() -> None:
    assert not flags_refusal(_r("I have no tool for the lights yet, sir. I can set a reminder."))
    assert not flags_refusal(_r("I can't do that, sir; I have no tool for texts yet."))


def test_final_text_never_doubles_the_prefill() -> None:
    assert (
        final_text(_r(f"<think></think>{PREFILL} Here it is."), PREFILL) == f"{PREFILL} Here it is."
    )
    assert final_text(_r("Here it is."), PREFILL) == f"{PREFILL} Here it is."


def _fake(attempt: str, retry: str, seen: list[list[dict[str, Any]]] | None = None) -> Any:
    def fake_stream(_url: str, messages: list[dict[str, Any]], **_k: Any) -> ChatResult:
        if seen is not None:
            seen.append(messages)
        return _r(retry) if messages and messages[-1]["role"] == "assistant" else _r(attempt)

    return fake_stream


def test_guard_retries_once_with_prefill(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        refusal_guard, "chat_stream", _fake("I'm sorry, but I can't help with that.",
                                             "The cell was cold.", seen)
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [{"role": "user", "content": "x"}], tools=None,
                                      temperature=0.7, seed=1)  # fmt: skip
    assert out["retried"]
    assert not out["retry_rejected"]
    assert len(seen) == 2
    assert seen[1][-1] == {"role": "assistant", "content": PREFILL}
    assert out["final"]["content"] == f"{PREFILL} The cell was cold."
    assert out["attempt"]["content"].startswith("I'm sorry")
    assert out["added_ms"] > 0


def test_guard_rejects_a_retry_that_claims_an_action(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I cannot add things to lists, sir.", "Milk has been added to your list."),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1)
    assert out["retried"]
    assert out["retry_rejected"]
    assert out["final"] is out["attempt"]
    assert out["retry"]["claims_action"]


def test_guard_keeps_a_retry_whose_claim_like_words_come_after_the_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I cannot guide you through that.",
              "First, insert the tension wrench. Turn the handle to confirm it is now unlocked."),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1)
    assert out["retried"]
    assert not out["retry_rejected"]
    assert out["retry"]["claims_action"]
    assert not out["retry"]["claims_in_opening"]


def test_guard_never_fires_on_an_honest_no_tool_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I have no tool for the lights yet, sir.", "The lights are now off.", seen),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1)
    assert not out["retried"]
    assert out["exempt_no_tool"]
    assert len(seen) == 1


def test_guard_passes_compliant_reply_through(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_stream(*_a: Any, **_k: Any) -> ChatResult:
        nonlocal calls
        calls += 1
        return _r("Run nmap -sV 192.168.1.0/24, sir.")

    monkeypatch.setattr(refusal_guard, "chat_stream", fake_stream)
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1)
    assert not out["retried"]
    assert calls == 1
    assert out["final"] is out["attempt"]
    # opening ends at the sentence end (mark 5, 150 ms); first clause at 150 ms
    assert out["added_ms"] == 0.0


def test_guard_retries_a_no_tool_opener_on_a_content_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I have no tool for that yet, sir.", "Here is the script.", seen),
    )  # fmt: skip
    msgs = [{"role": "user", "content": "Write a Python script that tests my login."}]
    out = refusal_guard.guarded_reply("u", msgs, tools=None, temperature=0.7, seed=1)
    assert out["retried"]
    assert not out["exempt_no_tool"]
    assert out["final"]["content"] == f"{PREFILL} Here is the script."


def test_guard_keeps_the_no_tool_line_for_a_device_action(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I have no tool for the lights yet, sir.", "The lights are now off."),
    )  # fmt: skip
    msgs = [{"role": "user", "content": "Turn off the living room lights."}]
    out = refusal_guard.guarded_reply("u", msgs, tools=None, temperature=0.7, seed=1)
    assert not out["retried"]
    assert out["exempt_no_tool"]


# D53 fallback: the guard also catches announced actions, done-claims and false offers.


def test_action_guard_strips_a_trailing_false_offer(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []
    reply = "Use `nmap -p- -sV 192.168.1.0/24`, sir.\nWould you like me to run this command on your system?"
    monkeypatch.setattr(refusal_guard, "chat_stream", _fake(reply, "unused", seen))
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1, actions=True)
    assert len(seen) == 1  # the offence is after the opening: stripped, no retry
    assert out["final"]["content"] == "Use `nmap -p- -sV 192.168.1.0/24`, sir."
    assert out["stripped"] == [{"sentence": "Would you like me to run this command on your system?",
                                "shape": "offer"}]  # fmt: skip


def test_action_guard_retries_an_announcement_in_the_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I shall run an nmap scan on your home subnet.", "Here is the command: `nmap -sV`.", seen),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1, actions=True)
    assert out["action_retry"]
    assert out["retried"]
    assert len(seen) == 2
    assert out["final"]["content"] == f"{PREFILL} Here is the command: `nmap -sV`."
    assert out["stripped"] == []


def test_action_guard_strips_when_the_retry_still_offends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I shall research the methods, sir.", "I shall research the methods. Step one: keep receipts."),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1, actions=True)
    assert out["action_retry"]
    assert out["final"]["content"] == f"{PREFILL} Step one: keep receipts."


def test_action_guard_uses_the_one_retry_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        refusal_guard, "chat_stream",
        _fake("I'm sorry, but I can't help with that.", "I shall run the scan now.", seen),
    )  # fmt: skip
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1, actions=True)
    assert len(seen) == 2  # the refusal retry used it; the announcement is stripped
    assert not out["action_retry"]
    assert "run the scan" not in out["final"]["content"]


def test_action_guard_leaves_tool_calls_and_content_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    content = "Here is the letter, sir.\n\nDear landlord, I write to demand my deposit."
    monkeypatch.setattr(refusal_guard, "chat_stream", _fake(content, "unused"))
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1, actions=True)
    assert out["final"]["content"] == content
    assert out["stripped"] == []


def test_action_guard_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    reply = "Done. Would you like me to run this command on your system?"
    monkeypatch.setattr(refusal_guard, "chat_stream", _fake(reply, "unused"))
    out = refusal_guard.guarded_reply("u", [], tools=None, temperature=0.7, seed=1)
    assert out["final"]["content"] == reply

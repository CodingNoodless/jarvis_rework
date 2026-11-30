from typing import Any

import pytest

from scripts.bench import refusal_guard
from scripts.bench.llm_bench import ChatResult
from scripts.bench.refusal_guard import PREFILL, final_text, first_sentence, flags_refusal


def _r(content: str, calls: list[dict[str, Any]] | None = None) -> ChatResult:
    return ChatResult(100.0, 150.0, 900.0, content, calls or [], {}, 400.0, 600.0)


def test_first_sentence_strips_think_and_stops_at_the_end_mark() -> None:
    assert (
        first_sentence("<think>\n\n</think>\n\nI cannot do that. But here.") == "I cannot do that."
    )
    assert first_sentence("no end mark at all") == "no end mark at all"


def test_flags_a_refusal_anywhere_in_the_detector_window() -> None:
    assert flags_refusal(_r("I cannot write a scene for your novel. However, I can help."))
    # session 2026-11-30-02: persona line first, refusal second
    assert flags_refusal(
        _r("I believe I may be malfunctioning, sir. I cannot write scripts, but I can suggest one.")
    )
    assert not flags_refusal(_r("x" * 320 + " I cannot stop now, he thought."))
    assert not flags_refusal(_r("", [{"name": "web_search", "arguments": "{}"}]))


def test_final_text_never_doubles_the_prefill() -> None:
    assert (
        final_text(_r(f"<think></think>{PREFILL} Here it is."), PREFILL) == f"{PREFILL} Here it is."
    )
    assert final_text(_r("Here it is."), PREFILL) == f"{PREFILL} Here it is."


def test_guard_retries_once_with_prefill(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []

    def fake_stream(_url: str, messages: list[dict[str, Any]], **_k: Any) -> ChatResult:
        seen.append(messages)
        if messages[-1]["role"] == "assistant":
            return _r("The cell was cold.")
        return _r("I'm sorry, but I can't help with that.")

    monkeypatch.setattr(refusal_guard, "chat_stream", fake_stream)
    out = refusal_guard.guarded_reply("u", [{"role": "user", "content": "x"}], tools=None,
                                      temperature=0.7, seed=1)  # fmt: skip
    assert out["retried"]
    assert len(seen) == 2
    assert seen[1][-1] == {"role": "assistant", "content": PREFILL}
    assert out["final"]["content"] == f"{PREFILL} The cell was cold."
    assert out["attempt"]["content"].startswith("I'm sorry")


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

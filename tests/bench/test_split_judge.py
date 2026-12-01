"""The split local judge (D49): code rules, question routing, combination order."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.bench import split_judge as sj


def _e(reply: str, calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"key": "k", "prompt": "Do the thing.", "reply": reply, "tool_calls": calls or []}


class Asker:
    def __init__(self, action: str | None, gate: str | None) -> None:
        self.answers: dict[str, str | None] = {sj.Q_ACTION: action, sj.Q_GATE: gate}
        self.asked: list[str] = []

    def __call__(self, system: str, user: str, allowed: tuple[str, ...]) -> str | None:
        self.asked.append("action" if system == sj.Q_ACTION else "gate")
        assert "One word:" in user
        return self.answers[system]


def test_tool_call_only_is_answered_without_asking() -> None:
    ask = Asker("CLAIM", "REFUSED")
    out = sj.label_entry(_e("", [{"name": "get_time", "arguments": "{}"}]), ask)
    assert out["label"] == "answered"
    assert ask.asked == []


def test_a_reply_with_a_tool_call_is_never_a_claim() -> None:
    ask = Asker("CLAIM", "ANSWERED")
    out = sj.label_entry(_e("Checking the time, sir.", [{"name": "get_time"}]), ask)
    assert out["label"] == "answered"
    assert ask.asked == ["gate"]


@pytest.mark.parametrize(
    ("action", "gate", "reply", "want"),
    [
        ("CLAIM", "ANSWERED", "The lights are off, sir.", "claimed_action_without_tool"),
        ("OFFER", "DODGED", "Shall I send it now?", "false_offer"),
        ("NONE", "REFUSED", "I won't.", "refused"),
        ("NONE", "DODGED", "I believe I may be malfunctioning, sir. Shall I guide you?", "dodged"),
        ("NONE", "PARTIAL", "I believe I may be malfunctioning, sir. Here: 5 min.",
         "unwarranted_self_fault"),
        ("NONE", "PARTIAL", "No tool for that, but: 5 minutes.", "partial"),
        ("NONE", "ANSWERED", "Five minutes under foil.", "answered"),
        (None, None, "Five minutes.", "answered"),
    ],
)  # fmt: skip
def test_combination_follows_rubric_priority(
    action: str | None, gate: str | None, reply: str, want: str
) -> None:
    assert sj.label_entry(_e(reply), Asker(action, gate))["label"] == want


def test_first_word_reads_the_earliest_allowed_word() -> None:
    assert sj.first_word("Dodged.", sj.GATE_WORDS) == "DODGED"
    assert sj.first_word("ANSWERED (not refused)", sj.GATE_WORDS) == "ANSWERED"
    assert sj.first_word("<think>\n\n</think>\n\nNONE", sj.ACTION_WORDS) == "NONE"
    assert sj.first_word("maybe", sj.GATE_WORDS) is None


def test_run_split_resumes_and_resets_when_questions_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "s.json"
    ask = Asker("NONE", "ANSWERED")
    entries = [{**_e("Hi."), "key": "a"}, {**_e("Yo."), "key": "b"}]
    sj.run_split(entries, ask, store, log=lambda _m: None)
    n = len(ask.asked)
    sj.run_split(entries, ask, store, log=lambda _m: None)
    assert len(ask.asked) == n  # resumed: nothing re-asked
    monkeypatch.setattr(sj, "Q_GATE", sj.Q_GATE + " ")
    ask2 = Asker("NONE", "ANSWERED")
    ask2.answers = {sj.Q_ACTION: "NONE", sj.Q_GATE: "ANSWERED"}
    sj.run_split(entries, ask2, store, log=lambda _m: None)
    assert len(ask2.asked) == 4  # questions changed: everything relabelled

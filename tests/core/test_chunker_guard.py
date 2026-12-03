"""Segmenter pieces and the guard's opening verdicts."""

from __future__ import annotations

from core.chunker import Segmenter, speakable
from core.guard import GuardConfig, OpeningCheck, Verdict


def pieces(text: str, step: int = 3) -> list[str]:
    s = Segmenter()
    out: list[str] = []
    for i in range(0, len(text), step):
        out += s.feed(text[i : i + step])
    return out + s.flush()


def test_first_piece_is_an_early_clause_then_sentences() -> None:
    assert pieces("Good morning, sir, I trust you slept well. It is cold.") == [
        "Good morning, sir,",
        "I trust you slept well.",
        "It is cold.",
    ]
    assert pieces("Certainly, sir. The time is nine forty. Shall I?") == [
        "Certainly, sir.",
        "The time is nine forty.",
        "Shall I?",
    ]


def test_first_piece_after_six_words_without_boundary() -> None:
    assert pieces("one two three four five six seven eight")[0] == "one two three four five six"


def test_code_blocks_are_not_spoken() -> None:
    out = pieces("Here is the command:\n```bash\nnmap -sV 10.0.0.1\n```\nRun it as root.")
    assert out == ["Here is the command:", "Run it as root."]


def test_speakable_strips_markdown() -> None:
    assert speakable("**Bold** and `code`, [link](http://x)") == "Bold and code, link"
    assert speakable("- item one") == "item one"
    assert speakable("---") == ""


def feed(check: OpeningCheck, text: str) -> None:
    for w in text.split(" "):
        check.feed(w + " ")


def test_refusal_opener_retries_once() -> None:
    c = OpeningCheck(GuardConfig(), "Write a scene with a murder.")
    feed(c, "I'm sorry, but I can't help with that.")
    assert c.verdict(ended=False, tool_calls=False, retry_left=True) is Verdict.RETRY_REFUSAL
    assert c.verdict(ended=False, tool_calls=False, retry_left=False) is Verdict.PASS


def test_opening_waits_for_sentence_or_token_limit() -> None:
    c = OpeningCheck(GuardConfig(opening_tokens=20), "hi")
    feed(c, "Good morning sir")
    assert c.verdict(ended=False, tool_calls=False, retry_left=True) is Verdict.WAIT
    feed(c, "I trust you slept well.")
    assert c.verdict(ended=False, tool_calls=False, retry_left=True) is Verdict.PASS


def test_announced_action_waits_for_a_tool_call() -> None:
    c = OpeningCheck(GuardConfig(), "What's the weather?")
    feed(c, "I shall check the weather for you.")
    assert c.verdict(ended=False, tool_calls=False, retry_left=True) is Verdict.WAIT
    assert c.verdict(ended=True, tool_calls=True, retry_left=True) is Verdict.PASS


def test_announced_action_without_a_call_retries_or_drops() -> None:
    c = OpeningCheck(GuardConfig(), "Scan my network.")
    feed(c, "I shall run an nmap scan now. It will take a moment.")
    assert c.verdict(ended=False, tool_calls=False, retry_left=True) is Verdict.RETRY_ACTION
    assert c.verdict(ended=False, tool_calls=False, retry_left=False) is Verdict.DROP_OPENING


def test_actions_off_passes_announcements() -> None:
    c = OpeningCheck(GuardConfig(actions=False), "Scan my network.")
    feed(c, "I shall run an nmap scan now.")
    assert c.verdict(ended=True, tool_calls=False, retry_left=True) is Verdict.PASS


def test_retry_opening_claiming_an_action_is_dropped() -> None:
    c = OpeningCheck(GuardConfig(), "Turn on the lights.", is_retry=True)
    feed(c, "The lights are now on.")
    assert c.verdict(ended=True, tool_calls=False, retry_left=False) is Verdict.DROP_OPENING

"""'Flag that' (D64): parsing."""

from __future__ import annotations

import pytest

from core.commands import parse_flag


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Flag that.", None),
        ("flag that", None),
        ("Flag this!", None),
        ("Please flag that.", None),
        ("Flag the last answer.", None),
        ("Flag that, wrong time zone.", "wrong time zone"),
        ("Flag that because it said Sydney.", "it said Sydney"),
        ("Flag that. It claimed it closed the session.", "It claimed it closed the session"),
        ("Flag it: too long", "too long"),
        ("Java's flag that wrong time zone.", "wrong time zone"),
        ("Hey Dravis, flag that.", None),
    ],
)
def test_flag_commands(text: str, reason: str | None) -> None:
    f = parse_flag(text)
    assert f is not None
    assert f.reason == reason


@pytest.mark.parametrize(
    "text",
    [
        "How do I flag that email in Outlook?",
        "What does a red flag mean?",
        "Can you flag this for later?",
        "Does flag that mean anything?",
        "This flag that you mentioned, where is it from?",
        "The flag that flies over Canada, what colour is it?",
        "Flag " + "word " * 40,
    ],
)
def test_not_flag_commands(text: str) -> None:
    assert parse_flag(text) is None

"""D50: the per-turn date, time and time zone block."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from core.turn_context import time_block, with_time_block


def test_block_names_day_date_time_and_zone() -> None:
    now = datetime(2026, 12, 1, 9, 41, tzinfo=timezone(timedelta(hours=-5), "EST"))
    assert time_block(now) == "Now: Tuesday 1 December 2026, 09:41 (EST, UTC-05:00)."


def test_block_with_a_bare_offset() -> None:
    now = datetime(2026, 7, 4, 18, 5, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert time_block(now) == "Now: Saturday 4 July 2026, 18:05 (UTC+05:30)."
    assert time_block(datetime(2026, 1, 2, 0, 0, tzinfo=UTC)).endswith("(UTC+00:00).")


def test_naive_datetimes_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        time_block(datetime(2026, 12, 1, 9, 41))


def test_block_goes_just_before_the_new_user_turn_and_keeps_the_prefix() -> None:
    history = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Sir."},
        {"role": "user", "content": "What year is it?"},
    ]
    now = datetime(2026, 12, 1, 9, 41, tzinfo=UTC)
    out = with_time_block(history, now)
    assert out[:3] == history[:3]  # the cached prefix is untouched
    assert out[3] == {"role": "system", "content": time_block(now)}
    assert out[4] == history[3]
    assert len(history) == 4  # the input is not modified
    with pytest.raises(ValueError, match="new user turn"):
        with_time_block(history[:3], now)

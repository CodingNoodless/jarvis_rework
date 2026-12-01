"""Per-turn context block (D50): the current local date, time and time zone.

The block goes in as a small system message just before the new user message, after the cached
persona, tool schemas and earlier turns. Earlier turns keep their own blocks, so the prompt only
grows at the end and the cached prefix never changes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any


def time_block(now: datetime) -> str:
    """One line, e.g. 'Now: Tuesday 1 December 2026, 09:41 (CET, UTC+01:00).'"""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("time_block needs a timezone-aware datetime")
    offset = now.utcoffset()
    assert offset is not None
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hh, mm = divmod(abs(minutes), 60)
    zone = now.tzname() or ""
    zone_part = f"{zone}, " if zone and not zone.startswith(("UTC", "+", "-")) else ""
    return f"Now: {now:%A} {now.day} {now:%B %Y, %H:%M} ({zone_part}UTC{sign}{hh:02d}:{mm:02d})."


def with_time_block(messages: Sequence[Mapping[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The messages with the time block inserted just before the final user message."""
    out = [dict(m) for m in messages]
    if not out or out[-1].get("role") != "user":
        raise ValueError("the last message must be the new user turn")
    out.insert(len(out) - 1, {"role": "system", "content": time_block(now)})
    return out

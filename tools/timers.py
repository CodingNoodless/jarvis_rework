"""set_timer: a countdown on the Core's scheduler (D65). When it's done, the voice loop says so
unprompted, in a gap in the conversation: "Your pasta timer is done, sir."
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from core.schedule import Scheduler, spoken_duration
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="set_timer",
    description="Start a countdown timer.",
    parameters={
        "type": "object",
        "properties": {
            "duration_seconds": {"type": "integer", "description": "Timer length in seconds."},
            "label": {"type": "string", "description": "Optional short label, e.g. 'pasta'."},
        },
        "required": ["duration_seconds"],
    },
)  # the eval's spec (evals/tools/starter_tools.json), unchanged

MAX_S = 24 * 3600
_DURATION_WORDS = frozenset(
    [
        "a",
        "an",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "fifteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "ninety",
        "hundred",
        "half",
        "quarter",
        "and",
        "of",
        "hour",
        "hours",
        "hr",
        "hrs",
        "minute",
        "minutes",
        "min",
        "mins",
        "second",
        "seconds",
        "sec",
        "secs",
        "timer",
    ]
)


def clean_label(label: str) -> str:
    """No label when the model passed the duration as the label ("ninety seconds")."""
    s = label.strip()
    words = [w for w in re.split(r"[\s,.\-]+", s.lower()) if w]
    if words and all(w.isdigit() or w in _DURATION_WORDS for w in words):
        return ""
    return s


def make_set_timer(scheduler: Scheduler) -> Tool:
    async def run(args: Mapping[str, JsonValue]) -> JsonValue:
        raw = args.get("duration_seconds")
        if not isinstance(raw, int | float) or isinstance(raw, bool) or raw <= 0:
            raise ValueError("duration_seconds must be a positive number of seconds")
        secs = min(float(raw), MAX_S)
        label = clean_label(str(args.get("label") or ""))
        item = scheduler.add("timer", label, scheduler.clock() + secs)
        name = f"{label} timer" if label else "timer"
        say = f"{name[0].upper() + name[1:]} set for {spoken_duration(secs)}, sir."
        return {"set": True, "id": item.id, "duration": spoken_duration(secs), "say": say}

    return Tool(SPEC, run)

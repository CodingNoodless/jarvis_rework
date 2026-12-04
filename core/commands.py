"""Voice commands the Core handles itself, before routing (D64).

"Jarvis, flag that" / "flag that, <reason>" marks the previous turn as bad in the local
transcript log. JARVIS confirms in two words ("Flagged, sir."). The command never reaches a
model and is not added to the conversation, so the next turn's context is unchanged. Flagged
turns go first in the daily report and become candidate eval cases and training examples
(filtered as usual, D49; never eval items in training).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FLAGGED = "Flagged, sir."
NOTHING_TO_FLAG = "Nothing to flag yet, sir."
PHRASES = (FLAGGED, NOTHING_TO_FLAG)

MAX_WORDS = 30
# A misheard wake word the loop didn't strip ("Java's", "Dravis", "Jargis": O44, D59).
_NAME = r"(?:(?:hey|hi|ok|okay)\W+)?[jdtg][a-z]*[rv][a-z]*(?:'s|s)\W+"
_FLAG = re.compile(
    rf"^\W*(?:{_NAME})?(?:please\s+)?flag\s+"
    r"(?:that|this|it|the\s+last\s+(?:one|answer|reply|response|turn))\b\W*(?:because\s+|reason\W*)?(?P<reason>.*?)\W*$",
    re.I | re.S,
)


@dataclass(frozen=True, slots=True)
class Flag:
    reason: str | None


def parse_flag(text: str) -> Flag | None:
    """A flag command (the wake phrase already stripped), or None. Only a short utterance that
    starts with "flag that / this / it / the last answer" counts, so a question about flagging
    ("how do I flag that email?") is answered as usual."""
    if len(text.split()) > MAX_WORDS:
        return None
    m = _FLAG.match(text.strip())
    if m is None:
        return None
    reason = m.group("reason").strip()
    return Flag(reason or None)

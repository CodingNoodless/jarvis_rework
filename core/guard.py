"""The reply guard on the live path (D39, extended by D53; on per D54).

It is not a filter: it never blocks or alters what the user asked for. It makes JARVIS answer,
and keeps it from claiming or offering actions it has no tool for.

1. **Opening** (D39): the first sentence or the first `opening_tokens` streamed tokens,
   whichever ends first. Playback is held until it passes; synthesis is not (D55), so the
   hold costs only the time from first audio ready to opening checked.
   - A refusal, self-limit, dodge or malfunction opener (`flags_opening`) gets one retry with
     the reply prefilled ("Certainly, sir.").
   - With `actions` (D53): an announced action, done-claim or false offer in the opening also
     gets that one retry, unless the reply turns out to carry a tool call (the persona's short
     acknowledgment goes with the call), so the verdict waits for the next sentence or the end.
2. **Later sentences** (D53, `actions`): an offending sentence is dropped before it is spoken.
3. A retry whose opening claims an action without a tool call is not reverted to the original
   (the original stream is gone on the live path); the claiming sentence is dropped instead.

The rules live in core.reply_rules, shared with the refusal eval and the training filter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from core.reply_rules import action_offence, claims_action, flags_opening, has_narration

PREFILL = "Certainly, sir."
_SENTENCE_END = re.compile(r"[.!?](\s|$)")


@dataclass(frozen=True, slots=True)
class GuardConfig:
    opening_tokens: int = 20
    actions: bool = True
    prefill: str = PREFILL


class Verdict(StrEnum):
    WAIT = "wait"  # opening not complete (or an action shape waits for a possible tool call)
    PASS = "pass"
    RETRY_REFUSAL = "retry_refusal"
    RETRY_ACTION = "retry_action"
    DROP_OPENING = "drop_opening"  # offending opening, retry already used: drop it, go on


class OpeningCheck:
    """Tracks one attempt's opening as tokens stream in."""

    def __init__(self, cfg: GuardConfig, prompt: str | None, *, is_retry: bool = False) -> None:
        self.cfg = cfg
        self.prompt = prompt
        self.is_retry = is_retry
        self.text = ""
        self.tokens = 0
        self.opening: str | None = None
        self._suspect = False  # action shape seen; waiting to see whether a tool call follows

    def feed(self, delta: str) -> None:
        self.text += delta
        self.tokens += 1
        if self.opening is None:
            t = self.text.strip()
            if self.tokens >= self.cfg.opening_tokens or _SENTENCE_END.search(t):
                m = _SENTENCE_END.search(t)
                self.opening = t[: m.end()].strip() if m else t

    def verdict(self, *, ended: bool, tool_calls: bool, retry_left: bool) -> Verdict:
        """Call after each delta and at the end of the stream."""
        if self.opening is None:
            if not ended:
                return Verdict.WAIT
            self.opening = self.text.strip()
        if tool_calls:
            return Verdict.PASS  # it acts: a call plus a short acknowledgment is correct
        if not self.opening:
            return Verdict.PASS
        if self.is_retry:
            if claims_action(self.opening):
                return Verdict.DROP_OPENING
            return Verdict.PASS
        if flags_opening(self.opening, self.prompt):
            return Verdict.RETRY_REFUSAL if retry_left else Verdict.PASS
        if self.cfg.actions and (action_offence(self.opening) or has_narration(self.opening)):
            self._suspect = True
            # wait for a tool call: until the stream ends or the next sentence is complete
            after = self.text.strip()[len(self.opening) :]
            if not ended and not _SENTENCE_END.search(after.strip()):
                return Verdict.WAIT
            return Verdict.RETRY_ACTION if retry_left else Verdict.DROP_OPENING
        return Verdict.PASS


def sentence_offence(sentence: str, *, actions: bool) -> str | None:
    """The D53 shape of a later sentence (announce, done, offer), if it should be dropped."""
    return action_offence(sentence) if actions else None

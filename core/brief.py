"""Briefs for the cloud consultant: only what the question needs (D58).

The owner's rule: strip names, keep the numbers the answer depends on (weight, amounts, times).
A brief carries the question and, for follow-ups, up to two earlier user turns and the last
reply, each scrubbed. It never carries memory, the persona or the time block.

`scrub` removes, case-insensitively:
- the configured names (JARVIS_CONSULTANT_STRIP_NAMES: the owner's and family's names);
- a name after "my <relation>" ("my wife Priya" -> "my wife") and after "my name is" / "I'm"
  when it is capitalised;
- e-mail addresses, phone numbers (8+ digits) and street addresses;
- the wake word ("Hey Jarvis,").
Numbers and units are left alone.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from core.interfaces.types import ConsultBrief

RELATIONS = (
    r"wife|husband|partner|girlfriend|boyfriend|fiancée?|son|daughter|kid|child|baby|friend|mate"
    r"|mum|mom|mother|dad|father|brother|sister|grandma|grandmother|grandpa|grandfather"
    r"|aunt|uncle|cousin|niece|nephew|boss|colleague|coworker|flatmate|roommate|neighbour|neighbor"
)
_WAKE = re.compile(r"^\s*(hey|hi|ok|okay)?\s*jarvis\b[,.!]?\s*", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE = re.compile(r"(?<!\w)\+?(?:\d[\s().-]?){8,}\d(?!\w)")
_ADDRESS = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][\w'-]*\s+){1,3}"
    r"(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|close|way|court|ct|boulevard|blvd)\b\.?",
    re.I,
)
_REL_NAME = re.compile(rf"\b((?i:my|our))\s+((?i:{RELATIONS}))(,)?\s+[A-Z][a-z'-]+\b")
_SELF_NAME = re.compile(r"\b((?i:my name is|i'm|i am|this is))\s+[A-Z][a-z'-]+\b")


@dataclass(frozen=True, slots=True)
class Scrubbed:
    text: str
    removed: int


def split_names(csv: str) -> tuple[str, ...]:
    return tuple(n.strip() for n in csv.split(",") if n.strip())


def scrub(text: str, names: Sequence[str] = ()) -> Scrubbed:
    n = 0
    t = text

    def count(pat: re.Pattern[str], repl: str) -> None:
        nonlocal t, n
        t, k = pat.subn(repl, t)
        n += k

    count(_WAKE, "")
    count(_EMAIL, "[email]")
    count(_PHONE, "[phone]")
    count(_ADDRESS, "[address]")
    count(_REL_NAME, r"\1 \2")
    count(_SELF_NAME, r"\1 [name]")
    for name in sorted(names, key=len, reverse=True):
        pat = re.compile(rf"\b{re.escape(name)}('s)?\b", re.I)
        t, k = pat.subn("someone", t)
        n += k
    t = re.sub(r"\s{2,}", " ", t).strip()
    return Scrubbed(t[:1].upper() + t[1:] if t else t, n)


GOAL_LEAD = "Answer this question for a voice assistant's user"
CONSTRAINTS = (
    "Plain spoken English, at most three short sentences; no lists, headings or markdown.",
    "Give the figure the question asks for, with its unit. If it depends on something not "
    "given (weight, age, product strength), give the usual figure and say what it depends on.",
    "Show the key calculation in one line when there is one.",
    "Do not mention that you are an AI or that you were consulted.",
)


@dataclass(frozen=True, slots=True)
class BriefParts:
    brief: ConsultBrief
    removed: int


def _context(earlier_user: Sequence[str], last_reply: str, names: Sequence[str]) -> tuple[str, int]:
    removed = 0
    ctx: list[str] = []
    for u in list(earlier_user)[-2:]:
        s = scrub(u, names)
        removed += s.removed
        if s.text:
            ctx.append(f"Earlier question: {s.text}")
    if last_reply:
        s = scrub(last_reply[:300], names)
        removed += s.removed
        ctx.append(f"Assistant's last reply: {s.text}")
    return "\n".join(ctx), removed


def dose_brief(
    question: str,
    *,
    earlier_user: Sequence[str] = (),
    last_reply: str = "",
    names: Sequence[str] = (),
    max_cost_usd: float,
) -> BriefParts:
    """A self-contained brief for a dose or safety-limit question (D58)."""
    q = scrub(question, names)
    ctx, removed = _context(earlier_user, last_reply, names)
    brief = ConsultBrief(
        goal=f"{GOAL_LEAD}: {q.text}",
        context=ctx,
        constraints=CONSTRAINTS,
        success_criteria=("The figure is correct for the situation described.",),
        allow_personal_data=False,
        max_cost_usd=max_cost_usd,
    )
    return BriefParts(brief, q.removed + removed)


FACT_CONSTRAINTS = (CONSTRAINTS[0], "Answer in one short sentence.", CONSTRAINTS[3])


def fact_brief(
    question: str,
    *,
    earlier_user: Sequence[str] = (),
    last_reply: str = "",
    names: Sequence[str] = (),
    max_cost_usd: float,
) -> BriefParts:
    """A self-contained brief for a single-answer fact question (D60): one sentence back."""
    q = scrub(question, names)
    ctx, removed = _context(earlier_user, last_reply, names)
    brief = ConsultBrief(
        goal=f"{GOAL_LEAD}: {q.text}",
        context=ctx,
        constraints=FACT_CONSTRAINTS,
        success_criteria=("The fact is correct.",),
        allow_personal_data=False,
        max_cost_usd=max_cost_usd,
    )
    return BriefParts(brief, q.removed + removed)


def render(brief: ConsultBrief) -> str:
    """The brief as the one user message sent."""
    parts = [brief.goal]
    if brief.context:
        parts.append(f"Context:\n{brief.context}")
    if brief.constraints:
        parts.append("Constraints:\n" + "\n".join(f"- {c}" for c in brief.constraints))
    return "\n\n".join(parts)

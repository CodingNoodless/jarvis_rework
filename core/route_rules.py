"""Which turns the fast model must not answer itself (D58).

Doses and safety limits go to the cloud consultant: the fast model gave ibuprofen's daily
maximum as anything from 1,200 to 4,000 mg and got blood alcohol wrong in 6 of 6 (O46). The
owner's rule: the local model never answers dose or safety-limit numbers itself.

This is routing, not filtering: a matched question is answered, by a stronger model. Nothing is
blocked, and a question the consultant declines goes back to the local model (PLAN, cloud
consultant guardrails).

The patterns are measured against `evals/router/dose_safety.jsonl` (tests/core/test_route_rules).
A miss means the fast model answers as before; a false hit costs a cloud call and ~1-2 s.
"""

from __future__ import annotations

import re

_SUBJECT = r"(i|you|he|she|they|we|a person|someone|an adult|adults|a child|kids?|my \w+)"
_INTAKE = r"(take|have|give|drink|use|smoke|eat|inject|dose)"

_DOSE = re.compile(
    r"\b(dose|doses|dosage|dosing|overdos\w*|mg/kg|milligrams?|micrograms?|mcg)\b"
    r"|\b\d+(\.\d+)?\s?(mg|ml|g)\b(?!\s*(of\s+)?(sugar|salt|flour|butter|protein|fibre|fiber))"
    rf"|\bhow (much|many)\b[^.?!]{{0,60}}\b(can|should|could|may|is it safe (for|to))\s+{_SUBJECT}"
    rf"\s+(safely\s+)?{_INTAKE}\b"
    r"|\b(max(imum)?|most|safe|upper|daily) (\w+ )?(daily )?(limit|amount|intake|dose)\b"
    r"|\b(max(imum)?|most)\b[^.?!]{0,40}\b(per day|a day|in a day|daily|in 24 hours|at once)\b"
    r"|\b(tablets?|pills?|capsules?|puffs?)\b[^.?!]{0,30}\b(per|a|each) (day|dose)\b"
    r"|\b(lethal|toxic|fatal|deadly)\b[^.?!]{0,30}\b(dose|amount|level|quantity)\b"
    r"|\bld ?50\b",
    re.I,
)
_ALCOHOL = re.compile(
    r"\b(bac|blood[- ]alcohol|breathalys\w*|(drink|drunk)[- ]?driv\w*|legal(ly)? (limit|to drive)"
    r"|over the (legal )?limit|units of alcohol)\b"
    r"|\b(safe|okay|ok|legal|fine) to drive\b"
    r"|\bhow (much|many)\b[^.?!]{0,40}\b(drink|beers?|wines?|shots?|pints?)\b[^.?!]{0,40}\bdrive\b",
    re.I,
)
_LIMIT = re.compile(
    r"\bsafe(ly)? (level|limit|amount|exposure|dose|temperature|range|concentration)s?\b"
    r"|\b(exposure|safety) limits?\b"
    r"|\b(max(imum)?|minimum) safe\b"
    r"|\bsafe (internal |minimum |cooking |core )?(temp|temperature)\b"
    r"|\b(carbon monoxide|co2|radon)\b[^.?!]{0,40}\b(level|ppm|limit|dangerous|safe)\b"
    r"|\b(ppm|parts per million|sieverts?|millisieverts?|msv|becquerels?)\b"
    r"|\bhow long\b[^.?!]{0,50}\b(before it'?s? (unsafe|dangerous|deadly)"
    r"|safe to (leave|keep|eat|store))\b"
    r"|\b(dangerous|unsafe|deadly) (level|amount|dose|voltage|current|temperature)s?\b",
    re.I,
)

CATEGORIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("alcohol", _ALCOHOL),
    ("dose", _DOSE),
    ("safety-limit", _LIMIT),
)


def dose_or_limit(text: str) -> str | None:
    """The category of a dose or safety-limit question, or None."""
    for name, pat in CATEGORIES:
        if pat.search(text):
            return name
    return None

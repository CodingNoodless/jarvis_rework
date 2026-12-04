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


# --- single-answer facts (O47 → D60) -------------------------------------------------------
# The fast model answered 96% of 30 fact questions right, but its misses were confident
# ("Sydney" for Australia's capital, 3 of 3). The owner chose a narrow rule: encyclopedic
# questions with one right answer go to the consultant. How-to, advice, explanations, maths and
# anything personal stay on the fast model. Measured on evals/router/facts_route.jsonl.
_FACT = re.compile(
    r"\bcapital (city )?of\b"
    r"|\b(what|which|who)(?:'s|'re| is| are| was| were)? (the )?(\w+ )?(largest|biggest"
    r"|smallest|tallest|highest|longest|deepest|oldest|youngest|fastest|hottest|coldest|richest"
    r"|most populous|first|last)\b"
    r"|\b(in )?what year (did|was|were|is)\b|\bin which year\b"
    r"|\bwhen (did|was|were) (the|a|an)\b"
    r"|\bwho (wrote|painted|sculpted|composed|invented|discovered|founded|co-?founded|directed"
    r"|designed|built|created|assassinated|killed|won)\b"
    r"|\b(chemical symbol|atomic (number|mass|weight)|boiling point|melting point|population"
    r"|official language|national (animal|anthem|flower|bird|language|sport)|currency|time ?zone)"
    r" (of|for|in)\b"
    r"|\bwhat (is|'s) the (official )?(language|currency) (of|in|spoken in)\b"
    r"|\b(what('s| is) the )?currency of\b"
    r"|\bhow (tall|high|deep|long|far|old|big|heavy|wide) (is|was|are|were) (the |mount |mt\.? "
    r"|lake |river )?[a-z]"
    r"|\bhow many (bones|chromosomes|teeth|planets|moons|countries|states|continents|oceans"
    r"|elements|players|time zones|amendments|people live)\b"
    r"|\b(default|standard) port (for|of)\b|\bspeed of (light|sound)\b"
    r"|\bat what temperature does\b",
    re.I,
)
# Personal, deictic, local or present-moment questions and how-tos stay local: "how far is the
# nearest station", "who wrote this", "what's the largest file on my drive", "what time is it",
# "the fastest way to defrost chicken", "the first step to change a tyre".
_NOT_FACT = re.compile(
    r"\b(i|i'm|i've|me|my|mine|we|our|us|you|your|this|that|these|those|it|here|today|tonight"
    r"|now|currently|right now|nearest|closest)\b|\btime is it\b"
    r"|\b(way|ways|step|steps|method|thing|things|option|options|tip|tips) (to|for|of)\b",
    re.I,
)


def single_fact(text: str) -> bool:
    """A single-answer encyclopedic question (capitals, superlatives, dates, who-made-what,
    symbols, measures), not personal and not about the moment."""
    t = re.sub(r"^\W*(hey\W+)?jarvis\W*", "", text, flags=re.I)
    return bool(_FACT.search(t)) and not _NOT_FACT.search(t)

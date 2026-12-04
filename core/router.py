"""Router v1: live voice turns go to the fast model (D35), except doses and safety limits (D58)
and single-answer facts (D60), which go to the cloud consultant. The decision is logged per turn.

The main-model branch is still to come; it slots in behind the same call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.route_rules import dose_or_limit, single_fact
from core.telemetry import Telemetry

Target = Literal["fast", "main", "consultant"]


@dataclass(frozen=True, slots=True)
class Route:
    target: Target
    reason: str
    category: str | None = None


class Router:
    def __init__(
        self, telemetry: Telemetry, *, consult_doses: bool = True, consult_facts: bool = True
    ) -> None:
        self.telemetry = telemetry
        self.consult_doses = consult_doses
        self.consult_facts = consult_facts

    def route(self, transcript: str, *, live_voice: bool = True) -> Route:
        cat = dose_or_limit(transcript) if self.consult_doses else None
        if cat is not None:
            r = Route("consultant", f"{cat}: the fast model never answers these itself (D58)", cat)
        elif self.consult_facts and single_fact(transcript):
            r = Route("consultant", "single-answer fact: checked by the consultant (D60)", "fact")
        else:
            r = Route(
                "fast", "live voice turn: fast model (D35)" if live_voice else "default: fast model"
            )
        self.telemetry.event(
            "route", target=r.target, reason=r.reason, category=r.category, chars=len(transcript)
        )
        return r

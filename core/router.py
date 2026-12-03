"""Router v0: every live voice turn goes to the fast model (D35).

The main-model and cloud-consultant branches are the next STATUS item; the decision is
already logged per turn so they slot in behind the same call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.telemetry import Telemetry

Target = Literal["fast", "main", "consultant"]


@dataclass(frozen=True, slots=True)
class Route:
    target: Target
    reason: str


class Router:
    def __init__(self, telemetry: Telemetry) -> None:
        self.telemetry = telemetry

    def route(self, transcript: str, *, live_voice: bool = True) -> Route:
        r = Route(
            "fast", "live voice turn: fast model (D35)" if live_voice else "default: fast model"
        )
        self.telemetry.event("route", target=r.target, reason=r.reason, chars=len(transcript))
        return r

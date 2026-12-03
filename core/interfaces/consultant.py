"""Cloud consultant interface: a stronger remote model consulted like a specialist."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from core.interfaces.types import ConsultBrief, ConsultResult, SpendReport


@runtime_checkable
class CloudConsultant(Protocol):
    """A remote model behind spending caps.

    Implementations must strip personal data unless the brief allows it, log every request,
    enforce the monthly and per-task spending caps, and return content tagged as untrusted.
    `on_text`, if given, receives the answer's text as it streams (for speech); the full answer
    is in the result either way.
    """

    async def consult(
        self, brief: ConsultBrief, *, on_text: Callable[[str], None] | None = None
    ) -> ConsultResult: ...

    async def spend(self) -> SpendReport: ...

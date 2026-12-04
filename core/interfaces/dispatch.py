"""Tool dispatch: the only way a proposed tool call is executed."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from core.interfaces.types import ToolCallProposal, ToolResult, ToolSpec


@runtime_checkable
class ToolDispatcher(Protocol):
    """Executes proposed calls and writes one append-only audit entry per call.

    A call naming a tool that is not registered executes nothing (D33)."""

    def specs(self) -> Sequence[ToolSpec]:
        """The registered tools, offered to the model."""
        ...

    async def execute(
        self, call: ToolCallProposal, *, request_id: str, max_tier: int | None = None
    ) -> ToolResult:
        """Run one call. A tool above `max_tier` (the device's trust, D66) is not run."""
        ...

"""Language model provider interface."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Protocol, runtime_checkable

from core.interfaces.types import ChatMessage, GenerationParams, LLMChunk, ProviderHealth, ToolSpec


@runtime_checkable
class LLMProvider(Protocol):
    """A chat model. It proposes tool calls; it never executes them.

    Implementations hold one persistent HTTP client for their server (see package docstring).
    """

    name: str

    def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[ToolSpec] = (),
        params: GenerationParams | None = None,
    ) -> AsyncIterator[LLMChunk]:
        """Stream the response as text deltas and tool-call proposals."""
        ...

    async def health(self) -> ProviderHealth: ...

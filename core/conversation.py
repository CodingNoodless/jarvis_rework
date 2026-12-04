"""The one conversation: persona (the cached prefix), then turns, each with its D50 time block.

Messages only grow at the end, so llama-server's cached prefix (persona + tools + earlier
turns) stays valid turn to turn. Trimming changes the prefix and forces the whole history to be
read again (measured: first token ~800 ms instead of ~50 ms), so it is rare and done between
turns: past `high_tokens` (estimated), the oldest whole turns go until the history is under
`low_tokens`; the caller then re-warms the cache while nobody is talking. After `idle_reset_s`
without a turn the history starts over.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from core.interfaces.types import ChatMessage, ToolCallProposal, ToolResult
from core.turn_context import time_block

CHARS_PER_TOKEN = 3.5  # rough estimate for English chat


def estimate_tokens(messages: Sequence[ChatMessage]) -> int:
    chars = sum(len(m.content) + 12 + sum(len(str(c.arguments)) + 40 for c in m.tool_calls)
                for m in messages)  # fmt: skip
    return int(chars / CHARS_PER_TOKEN)


class Conversation:
    def __init__(
        self,
        persona: str,
        high_tokens: int = 5000,
        low_tokens: int = 2500,
        hard_tokens: int = 6500,
        idle_reset_s: float = 900.0,
    ) -> None:
        self.persona = ChatMessage(role="system", content=persona)
        self.history: list[ChatMessage] = []
        self.high_tokens = high_tokens
        self.low_tokens = low_tokens
        self.hard_tokens = hard_tokens
        self.idle_reset_s = idle_reset_s
        self._last_turn: datetime | None = None

    def messages(self) -> list[ChatMessage]:
        return [self.persona, *self.history]

    def begin_turn(self, user_text: str, now: datetime) -> list[ChatMessage]:
        """Adds the time block and the user message; returns the prompt for this turn."""
        if self._last_turn and (now - self._last_turn).total_seconds() > self.idle_reset_s:
            self.history.clear()
        self._last_turn = now
        if estimate_tokens(self.history) > self.hard_tokens:  # safety net: the context limit
            self._drop_until(self.low_tokens)
        self.history.append(ChatMessage(role="system", content=time_block(now)))
        self.history.append(ChatMessage(role="user", content=user_text))
        return self.messages()

    def add_assistant(self, text: str, tool_calls: Sequence[ToolCallProposal] = ()) -> None:
        self.history.append(
            ChatMessage(role="assistant", content=text, tool_calls=tuple(tool_calls))
        )

    def add_tool_result(self, result: ToolResult) -> None:
        self.history.append(
            ChatMessage(
                role="tool", content=result.content, name=result.name, tool_call_id=result.call_id
            )
        )

    def trim(self) -> bool:
        """Between turns: past `high_tokens`, drop the oldest turns to under `low_tokens`.
        True if the history changed (the cached prefix must be re-warmed)."""
        if estimate_tokens(self.history) <= self.high_tokens:
            return False
        return self._drop_until(self.low_tokens)

    def _drop_until(self, target: int) -> bool:
        dropped = False
        while estimate_tokens(self.history) > target:
            starts = [
                i for i, m in enumerate(self.history)
                if m.role == "system" and m.content.startswith("Now:")
            ]  # fmt: skip
            if len(starts) < 2:
                break
            del self.history[: starts[1]]
            dropped = True
        return dropped

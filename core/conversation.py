"""The one conversation: persona (the cached prefix), then turns, each with its D50 time block.

Messages only grow at the end, so llama-server's cached prefix (persona + tools + earlier
turns) stays valid turn to turn. When the history passes `max_messages`, the oldest whole
turns are dropped (one cold prefill that turn). After `idle_reset_s` without a turn the history
starts over.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from core.interfaces.types import ChatMessage, ToolCallProposal, ToolResult
from core.turn_context import time_block


class Conversation:
    def __init__(self, persona: str, max_messages: int = 48, idle_reset_s: float = 900.0) -> None:
        self.persona = ChatMessage(role="system", content=persona)
        self.history: list[ChatMessage] = []
        self.max_messages = max_messages
        self.idle_reset_s = idle_reset_s
        self._last_turn: datetime | None = None

    def messages(self) -> list[ChatMessage]:
        return [self.persona, *self.history]

    def begin_turn(self, user_text: str, now: datetime) -> list[ChatMessage]:
        """Adds the time block and the user message; returns the prompt for this turn."""
        if self._last_turn and (now - self._last_turn).total_seconds() > self.idle_reset_s:
            self.history.clear()
        self._last_turn = now
        self.history.append(ChatMessage(role="system", content=time_block(now)))
        self.history.append(ChatMessage(role="user", content=user_text))
        self._trim()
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

    def _trim(self) -> None:
        """Drop the oldest turns (each starts at a time block) until within `max_messages`."""
        while len(self.history) > self.max_messages:
            starts = [
                i for i, m in enumerate(self.history)
                if m.role == "system" and m.content.startswith("Now:")
            ]  # fmt: skip
            if len(starts) < 2:
                return
            del self.history[: starts[1]]

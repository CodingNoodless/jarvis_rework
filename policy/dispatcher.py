"""Dispatcher v0: the only place a proposed tool call is executed (the policy engine in Phase 3).

- A call naming a tool that is not registered executes nothing (D33); neither does a call whose
  arguments are not a JSON object or lack a required key.
- Every call, executed or rejected, gets one append-only audit entry in
  `<data_dir>/audit/actions.jsonl`: time, request ID, call ID, tool, arguments, outcome,
  result (truncated) and duration. The file is only ever opened for appending.
- The result goes back to the model as JSON text.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import JsonValue

from core.interfaces.types import ToolCallProposal, ToolResult, ToolSpec
from core.telemetry import now_ms

ToolFn = Callable[[Mapping[str, JsonValue]], Awaitable[JsonValue]]
RESULT_LOG_CHARS = 500
# D66: a device below a tool's tier (the phone, until voice ID exists) is sent to the desk
DESK_ONLY = "I'll need you at the desk for that, sir."


@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec
    run: ToolFn
    tier: int = 0  # PLAN permission tier: 0 read-only, 1 acts on this PC (logged like all)


class Dispatcher:
    def __init__(self, audit_path: Path, tools: Sequence[Tool] = ()) -> None:
        self.audit_path = audit_path
        self._tools: dict[str, Tool] = {}
        for t in tools:
            self.register(t)

    def register(self, tool: Tool) -> None:
        if tool.spec.name in self._tools:
            raise ValueError(f"tool {tool.spec.name!r} is already registered")
        self._tools[tool.spec.name] = tool

    def specs(self) -> Sequence[ToolSpec]:
        return [t.spec for t in self._tools.values()]

    async def execute(
        self, call: ToolCallProposal, *, request_id: str, max_tier: int | None = None
    ) -> ToolResult:
        t0 = now_ms()
        tool = self._tools.get(call.name)
        problem = self._reject_reason(tool, call)
        if tool is not None and problem is None and max_tier is not None and tool.tier > max_tier:
            problem = f"tier {tool.tier} needs the desk (this device allows up to {max_tier})"
            result = ToolResult(
                call_id=call.id, name=call.name, ok=False, error=problem,
                content=json.dumps({"ok": False, "error": problem, "say": DESK_ONLY}),
            )  # fmt: skip
            outcome = "rejected"
        elif tool is None or problem is not None:
            result = ToolResult(
                call_id=call.id, name=call.name, ok=False,
                content=json.dumps({"ok": False, "error": problem}), error=problem,
            )  # fmt: skip
            outcome = "rejected"
        else:
            try:
                value = await tool.run(call.arguments)
                result = ToolResult(
                    call_id=call.id, name=call.name, ok=True,
                    content=json.dumps({"ok": True, "result": value}, ensure_ascii=False),
                )  # fmt: skip
                outcome = "ok"
            except Exception as e:  # a failing tool is reported to the model, not raised
                err = f"{type(e).__name__}: {e}"
                result = ToolResult(
                    call_id=call.id, name=call.name, ok=False,
                    content=json.dumps({"ok": False, "error": err}), error=err,
                )  # fmt: skip
                outcome = "error"
        await self._audit(request_id, call, outcome, result, now_ms() - t0)
        return result

    def _reject_reason(self, tool: Tool | None, call: ToolCallProposal) -> str | None:
        if tool is None:
            return f"no tool named {call.name!r}"
        if "_invalid_json" in call.arguments:
            return "arguments are not a JSON object"
        params = cast(dict[str, Any], tool.spec.parameters)
        required = cast(list[str], params.get("required") or [])
        missing = [k for k in required if k not in call.arguments]
        return f"missing required arguments: {', '.join(missing)}" if missing else None

    async def _audit(
        self, request_id: str, call: ToolCallProposal, outcome: str, result: ToolResult, ms: float
    ) -> None:
        tool = self._tools.get(call.name)
        entry = {
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "request_id": request_id,
            "call_id": call.id,
            "tool": call.name,
            "tier": tool.tier if tool is not None else None,
            "args": call.arguments,
            "outcome": outcome,
            "result": result.content[:RESULT_LOG_CHARS],
            "ms": round(ms, 2),
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        await asyncio.to_thread(self._append, line)

    def _append(self, line: str) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(line)

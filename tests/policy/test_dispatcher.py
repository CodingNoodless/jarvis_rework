"""Dispatcher: unknown tools execute nothing (D33), one append-only audit entry per call."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import JsonValue

from core.interfaces import ToolDispatcher
from core.interfaces.types import ToolCallProposal, ToolSpec
from policy.dispatcher import Dispatcher, Tool
from tools.time_tool import make_get_time, resolve_zone

NOW = datetime(2026, 12, 2, 9, 41, tzinfo=timezone(timedelta(hours=1), "CET"))


def entries(path: Path) -> list[dict[str, object]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


async def test_unknown_tool_executes_nothing_and_is_audited(tmp_path: Path) -> None:
    ran: list[str] = []

    async def boom(args: Mapping[str, JsonValue]) -> JsonValue:
        ran.append("x")
        return None

    d = Dispatcher(tmp_path / "audit.jsonl", [Tool(ToolSpec(name="real", description=""), boom)])
    assert isinstance(d, ToolDispatcher)
    r = await d.execute(ToolCallProposal(id="c1", name="open_door"), request_id="r1")
    assert not r.ok
    assert "no tool named" in (r.error or "")
    assert ran == []
    (e,) = entries(tmp_path / "audit.jsonl")
    assert e["outcome"] == "rejected"
    assert e["tool"] == "open_door"
    assert e["request_id"] == "r1"


async def test_invalid_or_missing_arguments_are_rejected(tmp_path: Path) -> None:
    async def run(args: Mapping[str, JsonValue]) -> JsonValue:
        return "ran"

    spec = ToolSpec(name="t", description="", parameters={"type": "object", "required": ["x"]})
    d = Dispatcher(tmp_path / "a.jsonl", [Tool(spec, run)])
    r1 = await d.execute(
        ToolCallProposal(id="1", name="t", arguments={"_invalid_json": "{"}), request_id="r"
    )
    r2 = await d.execute(ToolCallProposal(id="2", name="t", arguments={}), request_id="r")
    r3 = await d.execute(ToolCallProposal(id="3", name="t", arguments={"x": 1}), request_id="r")
    assert (r1.ok, r2.ok, r3.ok) == (False, False, True)
    assert json.loads(r3.content) == {"ok": True, "result": "ran"}
    assert [e["outcome"] for e in entries(tmp_path / "a.jsonl")] == ["rejected", "rejected", "ok"]


async def test_tool_errors_are_returned_not_raised(tmp_path: Path) -> None:
    async def bad(args: Mapping[str, JsonValue]) -> JsonValue:
        raise RuntimeError("down")

    d = Dispatcher(tmp_path / "a.jsonl", [Tool(ToolSpec(name="t", description=""), bad)])
    r = await d.execute(ToolCallProposal(id="1", name="t"), request_id="r")
    assert not r.ok
    assert "down" in (r.error or "")
    assert entries(tmp_path / "a.jsonl")[0]["outcome"] == "error"


async def test_audit_is_append_only(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_text('{"earlier": true}\n', encoding="utf-8")
    d = Dispatcher(path, [make_get_time(lambda: NOW)])
    await d.execute(ToolCallProposal(id="1", name="get_time"), request_id="r")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"earlier": true}'
    assert len(lines) == 2


async def test_get_time_local_and_city(tmp_path: Path) -> None:
    d = Dispatcher(tmp_path / "a.jsonl", [make_get_time(lambda: NOW)])
    local = json.loads(
        (await d.execute(ToolCallProposal(id="1", name="get_time"), request_id="r")).content
    )
    assert local["result"]["time"] == "09:41"
    assert local["result"]["date"] == "Wednesday 2 December 2026"
    tokyo = json.loads(
        (
            await d.execute(
                ToolCallProposal(id="2", name="get_time", arguments={"timezone": "Tokyo"}),
                request_id="r",
            )
        ).content
    )
    assert tokyo["result"]["time"] == "17:41"
    assert tokyo["result"]["timezone"] == "Asia/Tokyo"
    bad = await d.execute(
        ToolCallProposal(id="3", name="get_time", arguments={"timezone": "Atlantis"}),
        request_id="r",
    )
    assert not bad.ok


def test_resolve_zone_names() -> None:
    assert str(resolve_zone("London")) == "Europe/London"
    assert str(resolve_zone("new york")) == "America/New_York"
    assert str(resolve_zone("Asia/Kolkata")) == "Asia/Kolkata"

"""LLM provider SSE parsing, conversation layout (D50 blocks, trimming), router, server flags."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from core.config import Settings
from core.conversation import Conversation, estimate_tokens
from core.interfaces import LLMProvider
from core.interfaces.types import (
    ChatMessage,
    GenerationParams,
    ToolCallProposal,
    ToolResult,
    ToolSpec,
)
from core.llm.openai_compat import OpenAICompatLLM, message_json, parse_arguments
from core.router import Router
from core.services.llama_server import server_args
from core.telemetry import MemorySink, Telemetry

NOW = datetime(2026, 12, 2, 9, 41, tzinfo=timezone(timedelta(hours=1), "CET"))


def sse(*events: dict[str, Any]) -> bytes:
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return ("".join(lines) + "data: [DONE]\n\n").encode()


def delta(**d: Any) -> dict[str, Any]:
    return {"choices": [{"delta": d, "finish_reason": None}]}


def llm_with(body: bytes, seen: list[dict[str, Any]]) -> OpenAICompatLLM:
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return OpenAICompatLLM(
        "http://x/v1", client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


async def test_streams_text_then_finish() -> None:
    seen: list[dict[str, Any]] = []
    llm = llm_with(
        sse(
            delta(content="Good "),
            delta(content="morning, sir."),
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ),
        seen,
    )
    assert isinstance(llm, LLMProvider)
    chunks = [
        c
        async for c in llm.stream_chat(
            [ChatMessage(role="user", content="hi")],
            params=GenerationParams(max_tokens=64, temperature=0.7),
        )
    ]
    assert "".join(c.text_delta for c in chunks) == "Good morning, sir."
    assert chunks[-1].finish_reason == "stop"
    assert seen[0]["cache_prompt"] is True
    assert seen[0]["max_tokens"] == 64
    assert "tools" not in seen[0]


async def test_accumulates_streamed_tool_call() -> None:
    seen: list[dict[str, Any]] = []
    tc1 = {"index": 0, "id": "c1", "function": {"name": "get_time", "arguments": '{"tz'}}
    tc2 = {"index": 0, "function": {"arguments": '": "UTC"}'}}
    llm = llm_with(
        sse(
            delta(tool_calls=[tc1]),
            delta(tool_calls=[tc2]),
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ),
        seen,
    )
    tools = [ToolSpec(name="get_time", description="time", parameters={"type": "object"})]
    chunks = [
        c async for c in llm.stream_chat([ChatMessage(role="user", content="time?")], tools=tools)
    ]
    last = chunks[-1]
    assert last.finish_reason == "tool_calls"
    assert last.tool_calls == (ToolCallProposal(id="c1", name="get_time", arguments={"tz": "UTC"}),)
    assert seen[0]["tools"][0]["function"]["name"] == "get_time"


def test_invalid_arguments_are_kept_for_the_dispatcher() -> None:
    assert parse_arguments("{bad") == {"_invalid_json": "{bad"}
    assert parse_arguments("") == {}
    assert parse_arguments("[1]") == {"_invalid_json": "[1]"}


def test_assistant_tool_calls_and_tool_message_json() -> None:
    m = message_json(
        ChatMessage(
            role="assistant", content="", tool_calls=(ToolCallProposal(id="c1", name="get_time"),)
        )
    )
    assert m["tool_calls"][0]["function"] == {"name": "get_time", "arguments": "{}"}
    t = message_json(
        ChatMessage(role="tool", content='{"ok": true}', tool_call_id="c1", name="get_time")
    )
    assert t["tool_call_id"] == "c1"


def test_conversation_puts_time_block_before_each_user_turn() -> None:
    c = Conversation("PERSONA")
    p1 = c.begin_turn("What year is it?", NOW)
    assert [m.role for m in p1] == ["system", "system", "user"]
    assert p1[1].content.startswith("Now: Wednesday 2 December 2026, 09:41")
    c.add_assistant("It is 2026, sir.")
    p2 = c.begin_turn("And the time?", NOW + timedelta(minutes=1))
    assert p2[: len(p1)] == p1  # prefix unchanged: the cache stays valid
    assert [m.role for m in p2[len(p1) :]] == ["assistant", "system", "user"]


def test_conversation_keeps_tool_round() -> None:
    c = Conversation("P")
    c.begin_turn("time?", NOW)
    call = ToolCallProposal(id="c1", name="get_time")
    c.add_assistant("", [call])
    c.add_tool_result(ToolResult(call_id="c1", name="get_time", ok=True, content="09:41"))
    roles = [m.role for m in c.messages()]
    assert roles[-2:] == ["assistant", "tool"]


def test_conversation_trims_rarely_and_in_one_step() -> None:
    c = Conversation("P", high_tokens=200, low_tokens=100)
    trims = 0
    for i in range(30):
        c.begin_turn(f"question {i} " + "x" * 40, NOW + timedelta(seconds=i))
        c.add_assistant(f"answer {i} " + "y" * 60)
        trims += c.trim()
    assert 1 <= trims <= 10  # not every turn: the cached prefix survives most turns
    assert c.history[0].content.startswith("Now:")
    assert estimate_tokens(c.history) <= 200


def test_conversation_resets_when_idle() -> None:
    c = Conversation("P")
    c.begin_turn("q", NOW)
    c.add_assistant("a")
    c.begin_turn("later", NOW + timedelta(hours=2))
    assert [m.content for m in c.history if m.role == "user"] == ["later"]


def test_router_sends_live_voice_to_fast_model_and_logs_it() -> None:
    sink = MemorySink()
    r = Router(Telemetry(sink)).route("hello")
    assert r.target == "fast"
    assert sink.records[0]["name"] == "route"


def test_fast_server_flags_match_the_benchmarks() -> None:
    s = Settings()
    args = server_args(s)
    assert args[args.index("-m") + 1].endswith("fast-v3-merged.Q4_K_M.gguf")  # D54
    assert args[args.index("--port") + 1] == "8081"
    for flag in ("--jinja", "-np", "-ctk", "--fit"):
        assert flag in args

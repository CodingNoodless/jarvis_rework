"""LLMProvider for an OpenAI-compatible server (llama-server): streamed text and tool calls.

One long-lived httpx.AsyncClient per provider (a new client costs ~300 ms on Windows).
`cache_prompt` keeps llama-server's KV cache of the shared prefix (persona + tools + history).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any, cast

import httpx

from core.interfaces.types import (
    ChatMessage,
    GenerationParams,
    LLMChunk,
    ProviderHealth,
    ToolCallProposal,
    ToolSpec,
)


def message_json(m: ChatMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.name:
        out["name"] = m.name
    if m.tool_call_id:
        out["tool_call_id"] = m.tool_call_id
    if m.tool_calls:
        out["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for c in m.tool_calls
        ]  # fmt: skip
    return out


def tool_json(t: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
    }


def parse_arguments(raw: str) -> dict[str, Any]:
    """Tool arguments as an object; invalid JSON is kept for the dispatcher to reject."""
    try:
        val: object = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {"_invalid_json": raw}
    return cast(dict[str, Any], val) if isinstance(val, dict) else {"_invalid_json": raw}


class _CallAcc:
    def __init__(self) -> None:
        self.id = ""
        self.name = ""
        self.args = ""


class OpenAICompatLLM:
    def __init__(
        self,
        base_url: str,
        name: str = "fast",
        client: httpx.AsyncClient | None = None,
        timeout_s: float = 120.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.name = name
        self._client = client or httpx.AsyncClient(timeout=timeout_s)

    async def aclose(self) -> None:
        await self._client.aclose()

    def body(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        params: GenerationParams | None,
    ) -> dict[str, Any]:
        b: dict[str, Any] = {
            "messages": [message_json(m) for m in messages],
            "stream": True,
            "cache_prompt": True,
        }
        if tools:
            b["tools"] = [tool_json(t) for t in tools]
        if params is not None:
            if params.max_tokens is not None:
                b["max_tokens"] = params.max_tokens
            if params.temperature is not None:
                b["temperature"] = params.temperature
            if params.top_p is not None:
                b["top_p"] = params.top_p
            if params.stop:
                b["stop"] = list(params.stop)
        return b

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[ToolSpec] = (),
        params: GenerationParams | None = None,
    ) -> AsyncIterator[LLMChunk]:
        calls: dict[int, _CallAcc] = {}
        finish: str | None = None
        url = f"{self.base_url}/chat/completions"
        async with self._client.stream("POST", url, json=self.body(messages, tools, params)) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = cast(dict[str, Any], json.loads(data))
                choices = cast(list[dict[str, Any]], event.get("choices") or [])
                if not choices:
                    continue
                choice = choices[0]
                delta = cast(dict[str, Any], choice.get("delta") or {})
                tcs = cast(list[dict[str, Any]], delta.get("tool_calls") or [])
                if tcs and not calls:
                    yield LLMChunk(tool_call_started=True)
                for tc in tcs:
                    acc = calls.setdefault(int(tc.get("index", 0)), _CallAcc())
                    acc.id = str(tc.get("id") or acc.id)
                    fn = cast(dict[str, Any], tc.get("function") or {})
                    acc.name += str(fn.get("name") or "")
                    acc.args += str(fn.get("arguments") or "")
                text = delta.get("content")
                if text:
                    yield LLMChunk(text_delta=str(text))
                if choice.get("finish_reason"):
                    finish = str(choice["finish_reason"])
        proposals = tuple(
            ToolCallProposal(id=a.id or f"call_{i}", name=a.name, arguments=parse_arguments(a.args))
            for i, a in sorted(calls.items())
        )
        reason = "tool_calls" if proposals else ("length" if finish == "length" else "stop")
        yield LLMChunk(tool_calls=proposals, finish_reason=reason)

    async def health(self) -> ProviderHealth:
        root = self.base_url.removesuffix("/v1")
        try:
            r = await self._client.get(f"{root}/health", timeout=2.0)
        except httpx.HTTPError as e:
            return ProviderHealth(ok=False, detail=str(e))
        return ProviderHealth(ok=r.status_code == 200, model=self.name, detail=r.text[:200])

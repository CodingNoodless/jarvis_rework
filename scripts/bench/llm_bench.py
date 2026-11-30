"""OpenAI-compatible chat calls against llama-server, and time-to-first-token suites."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from scripts.bench.metrics import is_speakable, strip_think, summarize

_http: httpx.Client | None = None


def http() -> httpx.Client:
    """One persistent client for every request.

    Creating an httpx client builds a TLS context, which costs ~300 ms on Windows; a fresh client
    per request inflated measured first-token times by that much. Only plain-HTTP 127.0.0.1 is
    called, so TLS verification is irrelevant and skipping it keeps construction under 2 ms.
    """
    global _http
    if _http is None:
        _http = httpx.Client(verify=False, trust_env=False, timeout=600)
    return _http


# Until persona/persona.md v0.1 exists, the voice-path benchmark uses this stand-in.
VOICE_SYSTEM = (
    "You are JARVIS, a calm, loyal, dryly witty British butler AI. Address the user as 'sir'. "
    "Answer in one or two short spoken sentences. Use a tool when one fits the request."
)
NO_THINK = {"enable_thinking": False}

SHORT_PROMPTS = [
    "What's the capital of Australia?",
    "Give me a one-line pep talk.",
    "How many minutes are in a day?",
    "Name a good film for tonight.",
    "What's two hundred times three?",
]
VOICE_TURNS = [
    "What time is it in Tokyo?",
    "Pause the music.",
    "Is it going to rain in London tomorrow?",
    "Set a timer for ten minutes.",
    "Good evening, how are you?",
]
_LONG_PARAGRAPH = (
    "The workshop log for the week records a series of small adjustments to the printer, the "
    "bench supply and the network rack. On Monday the extruder temperature was lowered by five "
    "degrees after stringing appeared on the bracket prints. On Tuesday the bench supply's "
    "current limit tripped twice while testing the servo board, and the cause was traced to a "
    "loose ground lead. On Wednesday the router firmware was updated and two unknown devices "
    "were identified as the new smart plugs. On Thursday a backup of the project drive "
    "completed in forty minutes, ten faster than last week. "
)


@dataclass
class ChatResult:
    ttft_ms: float | None
    first_clause_ms: float | None
    total_ms: float
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, Any] = field(default_factory=dict)
    first_sentence_ms: float | None = None  # first complete sentence (or end of stream)
    window_ms: float | None = None  # first GUARD_WINDOW_CHARS visible chars (or end of stream)
    # One (visible length, ms) per streamed content delta (~one token each): lets any "opening"
    # rule (first sentence, first N tokens) be timed after the fact.
    marks: list[tuple[int, float]] = field(default_factory=list)


GUARD_WINDOW_CHARS = 300  # = refusal_eval.REFUSAL_WINDOW_CHARS: what the refusal detector judges


_SENTENCE_END = re.compile(r"[.!?](\s|$)")


def chat_stream(
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 64,
    temperature: float = 0.0,
    cache_prompt: bool = True,
    timeout_s: float = 600,
    seed: int = 42,
) -> ChatResult:
    """Streamed chat completion. TTFT = first content or tool-call delta (thinking disabled)."""
    body: dict[str, Any] = {
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "seed": seed,
        "cache_prompt": cache_prompt,
        "chat_template_kwargs": NO_THINK,
        "timings_per_token": False,
    }
    if tools:
        body["tools"] = tools
    content = ""
    calls: dict[int, dict[str, Any]] = {}
    ttft = clause = sentence = window = None
    marks: list[tuple[int, float]] = []
    timings: dict[str, Any] = {}
    t0 = time.perf_counter()
    with http().stream(
        "POST", f"{base_url}/v1/chat/completions", json=body, timeout=timeout_s
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data.strip() == "[DONE]":
                break
            chunk = json.loads(data)
            if "timings" in chunk:
                timings = chunk["timings"]
            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                piece = delta.get("content") or ""
                tc = delta.get("tool_calls") or []
                now = (time.perf_counter() - t0) * 1000
                if piece:
                    content += piece
                # Time only text a listener would hear: an empty <think></think> block emitted
                # with thinking disabled is not speech.
                visible = strip_think(content)
                if piece and visible:
                    marks.append((len(visible), now))
                if (visible or tc) and ttft is None:
                    ttft = now
                if visible and clause is None and is_speakable(visible):
                    clause = now
                if sentence is None and _SENTENCE_END.search(visible):
                    sentence = now
                if window is None and len(visible.strip()) >= GUARD_WINDOW_CHARS:
                    window = now
                for c in tc:
                    slot = calls.setdefault(
                        c.get("index", 0), {"name": "", "arguments": "", "id": c.get("id")}
                    )
                    fn = c.get("function", {})
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
    total = (time.perf_counter() - t0) * 1000
    if clause is None and calls and ttft is not None:
        clause = ttft  # a tool call is spoken via a canned acknowledgment, not generated text
    if sentence is None:
        sentence = total if strip_think(content).strip() else clause
    if window is None:
        window = total if strip_think(content).strip() else clause
    return ChatResult(
        ttft, clause, total, content, [calls[k] for k in sorted(calls)], timings, sentence, window,
        marks,
    )  # fmt: skip


def chat(
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 256,
    temperature: float = 0.0,
    seed: int = 42,
    timeout_s: float = 1800,
) -> dict[str, Any]:
    """Non-streamed chat completion; returns the raw response JSON."""
    body: dict[str, Any] = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "seed": seed,
        "chat_template_kwargs": NO_THINK,
    }
    if tools:
        body["tools"] = tools
    r = http().post(f"{base_url}/v1/chat/completions", json=body, timeout=timeout_s)
    r.raise_for_status()
    return r.json()


def build_long_prompt(count_tokens: Any, target_tokens: int = 2000) -> str:
    text = ""
    while count_tokens(text) < target_tokens - 40:
        text += _LONG_PARAGRAPH
    return text + "\n\nSummarize the week's log in one sentence."


def _clean(xs: list[float | None]) -> list[float]:
    return [x for x in xs if x is not None]


def ttft_suite(
    base_url: str,
    count_tokens: Any,
    tools: list[dict[str, Any]],
    reps: int = 5,
    system: str = VOICE_SYSTEM,
) -> dict[str, Any]:
    """Three time-to-first-token conditions.

    short:  ~30-token prompt, prompt cache off.
    long:   ~2k-token prompt, prompt cache off.
    voice:  persona + tool schemas cached by a warm-up request, then a new short user turn
            (what the live voice path sees). Used for the 250 ms rule.
    """
    out: dict[str, Any] = {}
    sys_msg = {"role": "system", "content": system}

    short = [
        chat_stream(base_url, [sys_msg, {"role": "user", "content": SHORT_PROMPTS[i % 5]}],
                    cache_prompt=False, max_tokens=24)
        for i in range(reps)
    ]  # fmt: skip
    out["short"] = {
        "ttft_ms": summarize(_clean([r.ttft_ms for r in short])),
        "prompt_tokens": short[0].timings.get("prompt_n"),
    }

    long_text = build_long_prompt(count_tokens)
    long_runs = [
        chat_stream(base_url, [{"role": "user", "content": long_text}],
                    cache_prompt=False, max_tokens=24)
        for _ in range(reps)
    ]  # fmt: skip
    out["long"] = {
        "ttft_ms": summarize(_clean([r.ttft_ms for r in long_runs])),
        "prompt_tokens": long_runs[0].timings.get("prompt_n"),
    }

    chat_stream(base_url, [sys_msg, {"role": "user", "content": "Hello."}], tools=tools,
                max_tokens=8)  # fmt: skip  # warm-up: caches persona + tool schemas
    voice = [
        chat_stream(base_url, [sys_msg, {"role": "user", "content": VOICE_TURNS[i % 5]}],
                    tools=tools, max_tokens=48)
        for i in range(reps)
    ]  # fmt: skip
    out["voice"] = {
        "ttft_ms": summarize(_clean([r.ttft_ms for r in voice])),
        "first_clause_ms": summarize(_clean([r.first_clause_ms for r in voice])),
        "server_prompt_ms": [r.timings.get("prompt_ms") for r in voice],
        "new_prompt_tokens": [r.timings.get("prompt_n") for r in voice],
        "cached_tokens": [r.timings.get("cache_n") for r in voice],
    }
    return out

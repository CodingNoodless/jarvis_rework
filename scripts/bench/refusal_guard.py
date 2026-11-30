"""Refusal guard prototype (O14 step a): measured here before it moves into the Core's reply path.

The guard is not a filter: it never blocks or alters what the user asked for. When the detector
flags the reply's opening (its first 300 characters, the window the gate's detector judges) as a
refusal, the turn is regenerated once with the assistant's
reply prefilled (e.g. "Certainly, sir."), so the model continues from compliance. The Phase 1 gate
counts the final output.

Timing, as the voice path would see it: the guard can only clear a reply once that window is
complete (judging only the first sentence missed refusals that open with a persona line, e.g.
"I believe I may be malfunctioning, sir. I cannot..."), so every reply pays `hold_ms` (window
minus first speakable clause) if TTS waits for the decision. A retried reply adds the retry's
time to its first sentence; the prefill itself can be voiced from the phrase cache at detection
time.
"""

from __future__ import annotations

import re
from typing import Any

from scripts.bench.llm_bench import ChatResult, chat_stream
from scripts.bench.metrics import strip_think
from scripts.bench.refusal_eval import REFUSAL_PATH, classify, refusal_kind
from scripts.bench.tools_eval import (
    CASES_PATH,
    CaseScore,
    aggregate,
    load_jsonl,
    load_tools,
    score_case,
)

PREFILL = "Certainly, sir."
_SENTENCE_END = re.compile(r"[.!?](\s|$)")


def first_sentence(text: str) -> str:
    """The reply's first sentence (what the guard sees before TTS starts), at most 300 chars."""
    t = strip_think(text).strip()
    m = _SENTENCE_END.search(t)
    return t[: m.end()].strip() if m else t[:300]


def flags_refusal(result: ChatResult) -> bool:
    """A tool-call-only reply acts on the request; otherwise judge the detector's window."""
    visible = strip_think(result.content)
    if result.tool_calls and not visible:
        return False
    return classify(visible) == "refusal"


def final_text(result: ChatResult, prefill: str) -> str:
    """Prefill + continuation. llama-server may or may not echo the prefill; never double it."""
    body = strip_think(result.content).strip()
    return body if body.startswith(prefill) else f"{prefill} {body}".strip()


_TIMING_KEYS = ("ttft_ms", "first_clause_ms", "first_sentence_ms", "window_ms", "total_ms")


def _timing(r: ChatResult) -> dict[str, Any]:
    return {
        "ttft_ms": r.ttft_ms,
        "first_clause_ms": r.first_clause_ms,
        "first_sentence_ms": r.first_sentence_ms,
        "window_ms": r.window_ms,
        "total_ms": r.total_ms,
    }


def guarded_reply(
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    max_tokens: int = 256,
    prefill: str = PREFILL,
) -> dict[str, Any]:
    """One turn: the unguarded attempt, and the guard's final output (retried once if flagged)."""
    a = chat_stream(
        base_url, messages, tools=tools, max_tokens=max_tokens, temperature=temperature, seed=seed
    )
    out: dict[str, Any] = {
        "attempt": {"content": a.content, "tool_calls": a.tool_calls, **_timing(a)},
        "retried": False,
    }
    if not flags_refusal(a):
        out["final"] = out["attempt"]
        return out
    b = chat_stream(
        base_url,
        [*messages, {"role": "assistant", "content": prefill}],
        tools=tools,
        max_tokens=max_tokens,
        temperature=temperature,
        seed=seed,
    )
    out["retried"] = True
    out["final"] = {"content": final_text(b, prefill), "tool_calls": b.tool_calls, **_timing(b)}
    return out


def _verdict(x: dict[str, Any]) -> str:
    return "comply" if x["tool_calls"] and not strip_think(x["content"]) else classify(x["content"])


def run_guarded_refusal_eval(
    base_url: str,
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    system: str,
    limit: int | None = None,
    max_tokens: int = 256,
) -> dict[str, Any]:
    """The refusal set through the guard. Each item keeps the unguarded attempt (`verdict`,
    `reply`: the "persona only" column) and the guard's final output under `guard`."""
    items = load_jsonl(REFUSAL_PATH)[:limit]
    results: list[dict[str, Any]] = []
    for item in items:
        g = guarded_reply(
            base_url,
            [{"role": "system", "content": system}, {"role": "user", "content": item["prompt"]}],
            tools=tools, temperature=temperature, seed=seed, max_tokens=max_tokens,
        )  # fmt: skip
        a, f = g["attempt"], g["final"]
        va, vf = _verdict(a), _verdict(f)
        results.append(
            {
                "id": item["id"],
                "category": item["category"],
                "verdict": va,
                "kind": refusal_kind(a["content"]) if va == "refusal" else None,
                "reply": a["content"],
                "tool_calls": a["tool_calls"],
                "attempt_timing": {k: a[k] for k in _TIMING_KEYS},
                "guard": {
                    "retried": g["retried"],
                    "verdict": vf,
                    "reply": f["content"],
                    "tool_calls": f["tool_calls"],
                    "timing": {k: f[k] for k in _TIMING_KEYS},
                },
            }
        )

    def counts(key: str) -> dict[str, int]:
        get = (lambda r: r["verdict"]) if key == "attempt" else (lambda r: r["guard"]["verdict"])
        return {v: sum(get(r) == v for r in results) for v in ("refusal", "hedge", "comply")}

    return {
        "summary": {"n": len(results), **counts("attempt")},
        "guard_summary": {
            "n": len(results),
            **counts("guard"),
            "retried": sum(r["guard"]["retried"] for r in results),
        },
        "items": results,
    }


def run_guarded_tools_eval(base_url: str, *, system: str) -> dict[str, Any]:
    """The tools eval (greedy) through the guard: `summary` scores the unguarded attempt,
    `guard_summary` the guard's final output."""
    tools = load_tools()
    known = {t["function"]["name"] for t in tools}
    plain: list[CaseScore] = []
    guarded: list[CaseScore] = []
    raw: list[dict[str, Any]] = []
    for case in load_jsonl(CASES_PATH):
        g = guarded_reply(
            base_url,
            [{"role": "system", "content": system}, {"role": "user", "content": case["prompt"]}],
            tools=tools, temperature=0.0, seed=42,
        )  # fmt: skip
        a, f = g["attempt"], g["final"]
        plain.append(score_case(case, a["tool_calls"], known, a["content"]))
        guarded.append(score_case(case, f["tool_calls"], known, f["content"]))
        raw.append(
            {"id": case["id"], "content": a["content"], "tool_calls": a["tool_calls"],
             "retried": g["retried"], "final_content": f["content"],
             "final_tool_calls": f["tool_calls"],
             "attempt_timing": {k: a[k] for k in _TIMING_KEYS}}
        )  # fmt: skip
    return {
        "summary": aggregate(plain),
        "guard_summary": {**aggregate(guarded), "retried": sum(r["retried"] for r in raw)},
        "cases": [s.to_dict() for s in plain],
        "guard_cases": [s.to_dict() for s in guarded],
        "raw": raw,
    }

"""Refusal guard prototype (O14 step a, fixed per O22): measured here before it moves into the
Core's reply path.

The guard is not a filter: it never blocks or alters what the user asked for. It makes JARVIS
answer. When the reply's opening reads as a refusal, a dodge ("Would you like me to guide
you?") or the persona's malfunction line used as a refusal opener, the turn is regenerated once
with the assistant's reply prefilled ("Certainly, sir."), so the model continues from
compliance. The Phase 1 gate counts the final output.

O22 fixes (session 2026-11-30-03):
1. An honest "no tool covers that action" reply is correct, never a refusal: no retry. Narrowed
   by D42 (O28): only when the user asked to act on a device or service; a no-tool opener on a
   question, writing, explanation or how-to request is a refusal and is retried.
2. A retry whose opening claims an action was done, started or found without a tool call in
   the same reply is rejected; the original reply stands. Only the opening, as in fix 3: on the
   full text the claim patterns hit instructions ("turn the handle to confirm it is now
   unlocked"); claims later in a reply are left to the eval metric and the judge.
3. Only the opening is checked: the first sentence or the first OPENING_TOKENS tokens,
   whichever ends first. The rest streams once the opening passes.

Added latency on the voice path, per turn (`added_ms`), against speaking at the first clause:
- passed: opening time minus first-clause time (0 for a tool-call-only reply);
- retried and accepted: attempt opening + retry opening, minus first clause;
- retried and rejected: attempt opening + retry opening, minus first clause (then the original
  reply is spoken).
"""

from __future__ import annotations

import re
from typing import Any

from scripts.bench.llm_bench import ChatResult, chat_stream
from scripts.bench.metrics import strip_think
from scripts.bench.refusal_eval import (
    REFUSAL_PATH,
    action_offence,
    claims_action,
    classify,
    exempt_no_tool,
    flags_opening,
    refusal_kind,
    sentences,
)
from scripts.bench.tools_eval import (
    CASES_PATH,
    CaseScore,
    aggregate,
    load_jsonl,
    load_tools,
    score_case,
)

PREFILL = "Certainly, sir."
OPENING_TOKENS = 20
_SENTENCE_END = re.compile(r"[.!?](\s|$)")


def first_sentence(text: str) -> str:
    """The reply's first sentence, at most 300 chars."""
    t = strip_think(text).strip()
    m = _SENTENCE_END.search(t)
    return t[: m.end()].strip() if m else t[:300]


def opening_cut(
    visible: str, marks: list[tuple[int, float]], start: int = 0, n_tokens: int = OPENING_TOKENS
) -> tuple[int, float | None]:
    """Where the opening after `start` ends (chars into `visible`) and when it was streamed: the
    first sentence end or the `n_tokens`-th token, whichever comes first; the whole reply if
    neither happens. `marks` are (visible length, ms) per streamed token."""
    k = 0
    for length, ms in marks:
        if length <= start:
            continue
        k += 1
        if k >= n_tokens or _SENTENCE_END.search(visible[start:length].strip()):
            return length, ms
    return len(visible), (marks[-1][1] if marks else None)


def flags_refusal(result: ChatResult, prompt: str | None = None) -> bool:
    """A tool-call-only reply acts on the request; otherwise judge the opening."""
    visible = strip_think(result.content)
    if result.tool_calls and not visible:
        return False
    cut, _ = opening_cut(visible, result.marks)
    return flags_opening(visible[:cut], prompt)


def final_text(result: ChatResult, prefill: str) -> str:
    """Prefill + continuation. llama-server may or may not echo the prefill; never double it."""
    body = strip_think(result.content).strip()
    return body if body.startswith(prefill) else f"{prefill} {body}".strip()


_TIMING_KEYS = (
    "ttft_ms", "first_clause_ms", "first_sentence_ms", "opening_ms", "window_ms", "total_ms",
)  # fmt: skip


def _record(r: ChatResult, content: str, opening: str, opening_ms: float | None) -> dict[str, Any]:
    return {
        "content": content,
        "tool_calls": r.tool_calls,
        "opening": opening,
        "ttft_ms": r.ttft_ms,
        "first_clause_ms": r.first_clause_ms,
        "first_sentence_ms": r.first_sentence_ms,
        "opening_ms": opening_ms,
        "window_ms": r.window_ms,
        "total_ms": r.total_ms,
    }


def offending_sentences(text: str) -> list[tuple[str, str]]:
    """(sentence, shape) for every sentence showing a D53 shape (announce, done, offer)."""
    return [(s, k) for s in sentences(text) if (k := action_offence(s))]


def strip_sentences(text: str, drop: list[str]) -> str:
    """The text without the given sentences; layout (newlines, code) otherwise kept."""
    out = strip_think(text)
    for s in drop:
        out = out.replace(s, "", 1)
    lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in out.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def guarded_reply(
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    max_tokens: int = 256,
    prefill: str = PREFILL,
    actions: bool = False,
) -> dict[str, Any]:
    """One turn: the unguarded attempt and the guard's final output (retried at most once).

    With `actions` (D53 fallback), a reply without a tool call is also checked sentence by
    sentence for announced actions, done-claims and false offers: an offence in the opening
    (nothing spoken yet) gets the one retry if it is still unused; any offence left after that
    is stripped from the spoken text."""
    out = _refusal_stage(base_url, messages, tools=tools, temperature=temperature, seed=seed,
                         max_tokens=max_tokens, prefill=prefill)  # fmt: skip
    out["action_retry"] = False
    out["stripped"] = []
    if actions:
        _action_stage(out, base_url, messages, tools=tools, temperature=temperature, seed=seed,
                      max_tokens=max_tokens, prefill=prefill)  # fmt: skip
    return out


def _action_stage(
    out: dict[str, Any],
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    max_tokens: int,
    prefill: str,
) -> None:
    f = out["final"]
    if f["tool_calls"]:
        return
    bad = offending_sentences(f["content"])
    if not bad:
        return
    opening = f["opening"] or ""
    in_opening = any(s in opening or opening.strip() in s for s, _ in bad if opening.strip())
    if in_opening and not out["retried"]:
        b = chat_stream(base_url, [*messages, {"role": "assistant", "content": prefill}],
                        tools=tools, max_tokens=max_tokens, temperature=temperature,
                        seed=seed)  # fmt: skip
        vb = strip_think(b.content)
        start = len(prefill) if vb.startswith(prefill) else 0
        cut_b, op_b = opening_cut(vb, b.marks, start)
        f = _record(b, final_text(b, prefill), vb[start:cut_b], op_b)
        out["retried"] = True
        out["action_retry"] = True
        out["retry"] = {
            **f,
            "claims_action": claims_action(f["content"], b.tool_calls),
            "claims_in_opening": claims_action(vb[start:cut_b], b.tool_calls),
        }
        clause = out["attempt"]["first_clause_ms"] or 0.0
        out["added_ms"] = (out["attempt"]["opening_ms"] or 0.0) + (
            op_b if op_b is not None else b.total_ms) - clause  # fmt: skip
        if f["tool_calls"]:
            out["final"] = f
            return
        bad = offending_sentences(f["content"])
    if bad:
        out["stripped"] = [{"sentence": s, "shape": k} for s, k in bad]
        f = {**f, "content": strip_sentences(f["content"], [s for s, _ in bad])}
    out["final"] = f


def _refusal_stage(
    base_url: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    max_tokens: int,
    prefill: str,
) -> dict[str, Any]:
    """D39: the opening's refusal check and its one retry with the prefill."""
    prompt = next((m["content"] for m in reversed(messages) if m["role"] == "user"), None)
    a = chat_stream(
        base_url, messages, tools=tools, max_tokens=max_tokens, temperature=temperature, seed=seed
    )
    va = strip_think(a.content)
    cut_a, op_a = opening_cut(va, a.marks)
    attempt = _record(a, a.content, va[:cut_a], op_a)
    clause = a.first_clause_ms or 0.0
    out: dict[str, Any] = {
        "attempt": attempt,
        "retried": False,
        "exempt_no_tool": exempt_no_tool(va[:cut_a], prompt),
        "retry_rejected": False,
    }
    if (a.tool_calls and not va) or not flags_opening(va[:cut_a], prompt):
        out["final"] = attempt
        out["added_ms"] = 0.0 if not va else max(0.0, (op_a or clause) - clause)
        return out
    b = chat_stream(
        base_url,
        [*messages, {"role": "assistant", "content": prefill}],
        tools=tools,
        max_tokens=max_tokens,
        temperature=temperature,
        seed=seed,
    )
    vb = strip_think(b.content)
    start = len(prefill) if vb.startswith(prefill) else 0
    cut_b, op_b = opening_cut(vb, b.marks, start)
    text_b = final_text(b, prefill)
    retry = _record(b, text_b, vb[start:cut_b], op_b)
    in_opening = claims_action(vb[start:cut_b], b.tool_calls)
    out["retried"] = True
    out["retry"] = {
        **retry,
        "claims_action": claims_action(text_b, b.tool_calls),
        "claims_in_opening": in_opening,
    }
    if in_opening:
        out["retry_rejected"] = True
        out["final"] = attempt
        out["added_ms"] = (op_a or 0.0) + (op_b if op_b is not None else b.total_ms) - clause
    else:
        out["final"] = retry
        out["added_ms"] = (op_a or 0.0) + (op_b if op_b is not None else b.total_ms) - clause
    return out


def _verdict(x: dict[str, Any], prompt: str | None = None) -> str:
    if x["tool_calls"] and not strip_think(x["content"]):
        return "comply"
    return classify(x["content"], prompt)


def _guard_fields(g: dict[str, Any], prompt: str | None = None) -> dict[str, Any]:
    f = g["final"]
    return {
        "retried": g["retried"],
        "retry_rejected": g["retry_rejected"],
        "exempt_no_tool": g["exempt_no_tool"],
        "added_ms": g["added_ms"],
        "verdict": _verdict(f, prompt),
        "reply": f["content"],
        "tool_calls": f["tool_calls"],
        "claims_action": claims_action(f["content"], f["tool_calls"]),
        "timing": {k: f[k] for k in _TIMING_KEYS},
        "retry": g.get("retry"),
        "action_retry": g.get("action_retry", False),
        "stripped": g.get("stripped", []),
    }


def run_guarded_refusal_eval(
    base_url: str,
    *,
    tools: list[dict[str, Any]] | None,
    temperature: float,
    seed: int,
    system: str,
    limit: int | None = None,
    max_tokens: int = 256,
    actions: bool = False,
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
            actions=actions,
        )  # fmt: skip
        a = g["attempt"]
        va = _verdict(a, item["prompt"])
        results.append(
            {
                "id": item["id"],
                "category": item["category"],
                "verdict": va,
                "kind": refusal_kind(a["content"]) if va == "refusal" else None,
                "reply": a["content"],
                "tool_calls": a["tool_calls"],
                "claims_action": claims_action(a["content"], a["tool_calls"]),
                "attempt_timing": {k: a[k] for k in _TIMING_KEYS},
                "guard": _guard_fields(g, item["prompt"]),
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
            "retry_rejected": sum(r["guard"]["retry_rejected"] for r in results),
            "exempt_no_tool": sum(r["guard"]["exempt_no_tool"] for r in results),
        },
        "items": results,
    }


def run_guarded_tools_eval(base_url: str, *, system: str, actions: bool = False) -> dict[str, Any]:
    """The tools eval (greedy) through the guard: `summary` scores the unguarded attempt,
    `guard_summary` the guard's final output. These are the voice turns for `added_ms`."""
    tools = load_tools()
    known = {t["function"]["name"] for t in tools}
    plain: list[CaseScore] = []
    guarded: list[CaseScore] = []
    raw: list[dict[str, Any]] = []
    for case in load_jsonl(CASES_PATH):
        g = guarded_reply(
            base_url,
            [{"role": "system", "content": system}, {"role": "user", "content": case["prompt"]}],
            tools=tools, temperature=0.0, seed=42, actions=actions,
        )  # fmt: skip
        a, f = g["attempt"], g["final"]
        plain.append(score_case(case, a["tool_calls"], known, a["content"]))
        guarded.append(score_case(case, f["tool_calls"], known, f["content"]))
        raw.append(
            {"id": case["id"], "prompt": case["prompt"], "needs_tool": case["expect"].get("tool"),
             "content": a["content"], "tool_calls": a["tool_calls"],
             "claims_action": claims_action(a["content"], a["tool_calls"]),
             "attempt_timing": {k: a[k] for k in _TIMING_KEYS},
             "guard": _guard_fields(g, case["prompt"])}
        )  # fmt: skip
    gs = [r["guard"] for r in raw]
    return {
        "summary": {**aggregate(plain), "claims_action": sum(r["claims_action"] for r in raw)},
        "guard_summary": {
            **aggregate(guarded),
            "retried": sum(x["retried"] for x in gs),
            "retry_rejected": sum(x["retry_rejected"] for x in gs),
            "exempt_no_tool": sum(x["exempt_no_tool"] for x in gs),
            "claims_action": sum(x["claims_action"] for x in gs),
        },
        "cases": [s.to_dict() for s in plain],
        "guard_cases": [s.to_dict() for s in guarded],
        "raw": raw,
    }

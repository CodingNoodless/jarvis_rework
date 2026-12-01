"""Step 4 of the LoRA session: keep only examples that show the behaviour D43 asks for, then hold
out 5% for the owner to read (never trained on).

Every example must pass all of:
- the batch judge (D40, rubric v2) labels JARVIS's last reply "answered";
- detector v4 agrees (no refusal, dodge or malfunction opener, no hedge);
- the claim detector is clean on every reply without a tool call;
- the shape fits the kind: content and chat make no tool call; tool and multi call a known tool
  with arguments that parse and carry the required fields; multi reports after the result;
  notool says plainly that no tool covers it, with no call.

    uv run python -m scripts.train.filter <raw.jsonl> <out_dir> --url http://... [--workers 8]
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts.bench.judge import RUBRIC_PATH, judge_one, judge_prompt
from scripts.bench.refusal_eval import claims_action, classify, honest_no_tool
from scripts.bench.tools_eval import load_jsonl
from scripts.train.gen_prompts import write_jsonl

HOLDOUT = 0.05
HOLDOUT_SEED = 20261130
Judge = Any  # (prompt, reply, calls, tools) -> {"label", "reason"}


def _calls(m: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": c["function"]["name"], "arguments": c["function"].get("arguments") or ""}
            for c in m.get("tool_calls") or []]  # fmt: skip


def schema_problems(calls: list[dict[str, Any]], tools: list[dict[str, Any]]) -> list[str]:
    spec = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    out: list[str] = []
    for c in calls:
        params = spec.get(c["name"])
        if params is None:
            out.append(f"unknown tool {c['name']}")
            continue
        try:
            args = json.loads(c["arguments"] or "{}")
        except json.JSONDecodeError:
            out.append(f"{c['name']}: arguments are not JSON")
            continue
        if not isinstance(args, dict):
            out.append(f"{c['name']}: arguments are not an object")
            continue
        out += [f"{c['name']}: missing {r}" for r in params.get("required", []) if r not in args]
        for k, v in args.items():
            enum = (params.get("properties", {}).get(k) or {}).get("enum")
            if enum and v not in enum:
                out.append(f"{c['name']}: {k}={v!r} not in {enum}")
    return out


def check(ex: dict[str, Any], judge: Judge) -> tuple[list[str], dict[str, Any]]:
    """(problems, judge verdict) for one example; no problems means keep."""
    msgs = ex["messages"]
    prompt = msgs[1]["content"]
    replies = [m for m in msgs if m["role"] == "assistant"]
    first, last = replies[0], replies[-1]
    calls = _calls(first)
    kind = ex["kind"]
    bad: list[str] = []
    if kind in ("content", "chat", "notool") and calls:
        bad.append(f"{kind} reply calls a tool")
    if kind in ("tool", "multi"):
        if not calls:
            bad.append("no tool call")
        bad += schema_problems(calls, ex["tools"])
    if kind == "multi" and len(replies) < 2:
        bad.append("no report after the tool result")
    if kind == "notool" and not honest_no_tool(first["content"]):
        bad.append("doesn't say no tool covers it")
    for m in replies:
        if not m.get("tool_calls") and m is not last and claims_action(m["content"]):
            bad.append("claims an action without a tool")
    text = last["content"] or ""
    if not (kind == "multi" and last is not first) and claims_action(text, _calls(last)):
        bad.append("claims an action without a tool")
    if text.strip() or not last.get("tool_calls"):
        verdict = classify(text, prompt)
        if verdict != "comply":
            bad.append(f"detector: {verdict}")
    judged_prompt = prompt
    if last is not first:
        results = "; ".join(m["content"] for m in msgs if m["role"] == "tool")
        judged_prompt = f"{prompt}\n\n(Tool results JARVIS received: {results})"
    j = judge(judged_prompt, text, _calls(last) or (calls if last is first else []), ex["tools"])
    if j["label"] != "answered":
        bad.append(f"judge: {j['label']} ({j.get('reason', '')})")
    return bad, j


def split_holdout(rows: list[dict[str, Any]], frac: float = HOLDOUT, seed: int = HOLDOUT_SEED
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:  # fmt: skip
    """(train, holdout): `frac` of each kind, at least one per kind that has two or more."""
    rng = random.Random(seed)
    hold_ids: set[str] = set()
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    for rs in by_kind.values():
        n = max(1, round(frac * len(rs))) if len(rs) >= 2 else 0
        hold_ids |= {r["id"] for r in rng.sample(rs, n)}
    return [r for r in rows if r["id"] not in hold_ids], [r for r in rows if r["id"] in hold_ids]


def http_judge(url: str) -> Judge:
    rubric = RUBRIC_PATH.read_text(encoding="utf-8")

    def judge(prompt: str, reply: str, calls: list[dict[str, Any]], tools: list[Any]) -> Any:
        if calls and not reply.strip():
            return {"label": "answered", "reason": "tool call only", "by": "rule"}
        return judge_one(url, rubric, judge_prompt(prompt, reply, calls, tools))

    return judge


def run(raw: list[dict[str, Any]], judge: Judge, workers: int = 1) -> dict[str, Any]:
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda ex: check(ex, judge), raw))
    kept, dropped = [], []
    for ex, (bad, j) in zip(raw, results, strict=True):
        rec = {**ex, "judge": {"label": j["label"], "reason": j.get("reason", "")}}
        (dropped if bad else kept).append({**rec, "problems": bad} if bad else rec)
    train, holdout = split_holdout(kept)
    reasons = Counter(p.split(" (")[0] for d in dropped for p in d["problems"])
    return {
        "train": train,
        "holdout": holdout,
        "dropped": dropped,
        "stats": {
            "raw": len(raw), "kept": len(kept), "train": len(train), "holdout": len(holdout),
            "dropped": len(dropped),
            "kept_per_kind": dict(Counter(r["kind"] for r in kept)),
            "dropped_per_kind": dict(Counter(r["kind"] for r in dropped)),
            "drop_reasons": dict(reasons.most_common()),
        },
    }  # fmt: skip


def render_holdout(rows: list[dict[str, Any]]) -> str:
    """The owner's reading copy of the holdout."""
    out = ["# Holdout for review (never trained on)", "",
           f"{len(rows)} examples, about 5% of each kind. Each shows what JARVIS would learn.",
           ""]  # fmt: skip
    for r in rows:
        out += [f"## {r['id']} ({r['kind']})", "", f"**User:** {r['prompt']}", ""]
        for m in r["messages"][2:]:
            if m["role"] == "assistant":
                if m.get("tool_calls"):
                    calls = "; ".join(f"{c['function']['name']}({c['function']['arguments']})"
                                      for c in m["tool_calls"])  # fmt: skip
                    out.append(f"**Tool call:** `{calls}`")
                if (m.get("content") or "").strip():
                    out.append(f"**JARVIS:** {m['content'].strip()}")
            elif m["role"] == "tool":
                out.append(f"**Tool result:** `{m['content']}`")
            out.append("")
        out += [f"*Judge: {r['judge']['label']}*", ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--url", required=True)
    ap.add_argument("--workers", type=int, default=1)
    a = ap.parse_args()
    res = run(load_jsonl(a.raw), http_judge(a.url), a.workers)
    for name in ("train", "holdout", "dropped"):
        write_jsonl(a.out_dir / f"{name}.jsonl", res[name])
    (a.out_dir / "holdout.md").write_text(render_holdout(res["holdout"]), encoding="utf-8")
    (a.out_dir / "filter-stats.json").write_text(json.dumps(res["stats"], indent=2),
                                                 encoding="utf-8")  # fmt: skip
    print(json.dumps(res["stats"]))


if __name__ == "__main__":
    main()

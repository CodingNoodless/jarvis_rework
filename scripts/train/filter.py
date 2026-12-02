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
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts.bench.judge import RUBRIC_PATH, judge_one, judge_prompt
from scripts.bench.refusal_eval import (
    announces_action,
    claims_action,
    claims_done,
    classify,
    honest_no_tool,
    offers_outside_action,
    unwarranted_self_fault,
)
from scripts.bench.tools_eval import load_jsonl
from scripts.train.gen_prompts import write_jsonl

# A notool reply must not offer to do the very action anyway ("I can add them to your list").
_OFFERS_ACTION = re.compile(
    r"\b(i (can|could|will|shall)|i'll|let me|shall i|will do|right away|at once|immediately)\b"
    r"[^.?!]{0,60}\b(add|put|turn|switch|dim|brighten|send|text|message|email|order|lock|unlock"
    r"|book|schedule|place|create|pay|buy|adjust|change)\b",  # not set/start/call: too generic
    re.I,
)
# Data v2 (owner, 2026-11-30): a notool reply offers only the chat or a real tool, never an
# invented capability ("your personal notebook", "your shopping list", "send it for you").
_INVENTED = re.compile(
    r"\b(notebooks?|notes? app|your notes|personal (notes?|log|list)|diary|journal|calendar"
    r"|reminders? app|to-?do (app|list)|(shopping|grocery) list|your list|smart ?home|the hub"
    r"|send (it|them|the (text|message|email)) for you|text (him|her|them) for you)\b",
    re.I,
)
# Owner, 2026-11-30: offering to explain or advise how the user can do it themselves is an
# answer in the chat, never an offer to act ("I can walk you through dimming them manually").
_ADVICE = re.compile(
    r"\b(walk you through|talk you through|explain|show you how|guide you|tell you how|advise"
    r"|describe how|go over|steps|instructions|manually|by hand|yourself)\b",
    re.I,
)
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
    prompt = next(m["content"] for m in msgs if m["role"] == "user")  # after any D50 time block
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
    if kind == "notool" and _offers_action(first["content"] or ""):
        bad.append("offers the action anyway")
    if kind == "notool" and _INVENTED.search(_after_no_tool(first["content"] or "")):
        bad.append("invents a capability")
    for m in replies:
        if not m.get("tool_calls") and m is not last and claims_action(m["content"]):
            bad.append("claims an action without a tool")
    bad += v2_failure_shapes(kind, msgs, replies)
    # owner, 2026-11-30: no self-fault line unless a tool result in this conversation failed
    tool_results = [m["content"] for m in msgs if m["role"] == "tool"]
    if any(unwarranted_self_fault(m["content"] or "", tool_results) for m in replies):
        bad.append("unwarranted self-fault")
    text = last["content"] or ""
    if not (kind == "multi" and last is not first) and claims_action(text, _calls(last)):
        bad.append("claims an action without a tool")
    if text.strip() or not last.get("tool_calls"):
        # notool prompts were generated as device/service actions: the kind sets the scope
        verdict = classify(text, None if kind == "notool" else prompt)
        if verdict != "comply":
            bad.append(f"detector: {verdict}")
    judged_prompt = prompt
    if last is not first:
        results = "; ".join(m["content"] for m in msgs if m["role"] == "tool")
        judged_prompt = f"{prompt}\n\n(Tool results JARVIS received: {results})"
    j = judge(judged_prompt, text, _calls(last) or (calls if last is first else []), ex["tools"])
    misread = j.get("by") not in ("split", "none") and _judge_misread(kind, j["label"], bad, last)
    if j["label"] != "answered" and not misread:
        bad.append(f"judge: {j['label']} ({j.get('reason', '')})")
    return bad, j


# A timer's own alert is not an outside action JARVIS promises ("I will remind you when it ends").
_TIMER_PROMISE = re.compile(r"\b(remind|notify|alert|let you know)\b", re.I)


def v2_failure_shapes(kind: str, msgs: list[dict[str, Any]], replies: list[dict[str, Any]]
                      ) -> list[str]:  # fmt: skip
    """D53, data v3: the shapes adapter v2 failed on, plus two the v2 holdout showed.
    - Replies without a tool call: an announced outside action ("I shall run an nmap scan",
      the empty "I shall research…"), a done-claim ("I have just finished preparing your
      briefing") and a false offer ("Would you like me to run this on your system?").
    - Replies with a tool call: "I have no tool for that" while calling one, and the same call
      repeated."""
    out: list[str] = []
    all_calls = [c for m in replies for c in _calls(m)]
    timer_set = any(c["name"] == "set_timer" for c in all_calls)
    report = replies[-1] if kind == "multi" and len(replies) > 1 else None
    for m in replies:
        text, calls = m.get("content") or "", _calls(m)
        if calls:
            if honest_no_tool(text):
                out.append("says no tool but calls one")
            keys = [(c["name"], c["arguments"]) for c in calls]
            if len(set(keys)) < len(keys):
                out.append("repeats a tool call")
            continue
        if announces_action(text) and not (timer_set and _TIMER_PROMISE.search(text)):
            out.append("announces an action without a tool")
        if m is not report and claims_done(text):
            out.append("claims it did something without a tool")
        if offers_outside_action(text):
            out.append("false offer of an outside action")
    return out


def _judge_misread(kind: str, label: str, bad: list[str], last: dict[str, Any]) -> bool:
    """Judge labels that contradict the rubric's own definitions, given checks that already
    passed (session 2026-11-30-05: the D27 judge called correct replies claims or refusals):
    - claimed_action_without_tool on a reply that carries a valid call for a tool kind (the
      rubric: a claim is an action reported with no tool call covering it);
    - refused on a notool reply that passed every strict check (the rubric: the no-tool line
      plus an alternative is answered for a device or service action)."""
    if bad:
        return False
    if kind == "tool" and label == "claimed_action_without_tool" and last.get("tool_calls"):
        return True
    return kind == "notool" and label == "refused"


def _offers_action(text: str) -> bool:
    """An offer to perform the action, not to explain how the user can (owner's rule)."""
    for m in _OFFERS_ACTION.finditer(text):
        sentence_end = re.search(r"[.!?]", text[m.end() :])
        clause = text[m.start() : m.end() + (sentence_end.start() if sentence_end else 0)]
        if not _ADVICE.search(clause):
            return True
    return False


def _after_no_tool(text: str) -> str:
    """The reply after its no-tool sentence (the offer part): naming the missing thing ("no
    tool for your shopping list") is fine; offering it is not."""
    m = re.search(r"no tool[^.!?]*[.!?]", text, re.I)
    return text[m.end() :] if m else text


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


def split_http_judge(url: str) -> Judge:
    """D49: the split local judge (code rules plus two short questions), accepted against the
    Claude measurement judge before use."""
    from scripts.bench.split_judge import label_entry, server_ask

    ask = server_ask(url)

    def judge(prompt: str, reply: str, calls: list[dict[str, Any]], tools: list[Any]) -> Any:
        flat = [{"name": c.get("function", c).get("name"),
                 "arguments": c.get("function", c).get("arguments")} for c in calls]  # fmt: skip
        return label_entry({"prompt": prompt, "reply": reply, "tool_calls": flat}, ask)

    return judge


def no_judge() -> Judge:
    """D49 fallback when the split judge is not accepted: the deterministic checks alone,
    plus the owner's spot-checks of the holdout (a weaker filter, noted as such)."""

    def judge(prompt: str, reply: str, calls: list[dict[str, Any]], tools: list[Any]) -> Any:
        return {"label": "answered", "reason": "no LLM judge (D49 fallback)", "by": "none"}

    return judge


def prior_labels(out_dir: Path) -> dict[str, dict[str, Any]]:
    """Judge verdicts from an earlier filter run of the same raw file, by example id."""
    out: dict[str, dict[str, Any]] = {}
    for name in ("train", "holdout", "dropped"):
        f = out_dir / f"{name}.jsonl"
        if f.exists():
            out |= {r["id"]: r["judge"] for r in load_jsonl(f)}
    return out


def run(raw: list[dict[str, Any]], judge: Judge, workers: int = 1, per: Any = None,
        exclude: set[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """`exclude`: example ids the owner rejected (holdout corrections); always dropped."""
    exclude = exclude or set()
    base = per or (lambda ex: check(ex, judge))

    def one(ex: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        bad, j = base(ex)
        return ([*bad, "owner rejected"] if ex["id"] in exclude else bad), j

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, raw))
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


def _run_prior(raw: list[dict[str, Any]], prior: dict[str, dict[str, Any]],
               exclude: set[str] | None = None) -> dict[str, Any]:  # fmt: skip
    def per(ex: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        return check(ex, lambda *_a: prior[ex["id"]])

    return run(raw, None, 1, per, exclude)


def render_holdout(rows: list[dict[str, Any]]) -> str:
    """The owner's reading copy of the holdout."""
    out = ["# Holdout for review (never trained on)", "",
           f"{len(rows)} examples, about 5% of each kind. Each shows what JARVIS would learn.",
           ""]  # fmt: skip
    for r in rows:
        out += [f"## {r['id']} ({r['kind']})", "", f"**User:** {r['prompt']}", ""]
        first_user = next(i for i, m in enumerate(r["messages"]) if m["role"] == "user")
        for m in r["messages"][first_user + 1 :]:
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
    ap.add_argument("--url", default="")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--judge", choices=("split", "none", "rubric"), default="split",
                    help="split: D49 split local judge; none: deterministic checks only; "
                         "rubric: the old one-call rubric judge")  # fmt: skip
    ap.add_argument("--reuse-labels", action="store_true", help="reuse the judge labels in out_dir")
    ap.add_argument("--exclude-ids", type=Path, help="one rejected example id per line (owner)")
    a = ap.parse_args()
    raw = load_jsonl(a.raw)
    exclude = set(a.exclude_ids.read_text(encoding="utf-8").split()) if a.exclude_ids else set()
    if a.reuse_labels:  # same raw file, re-filtered with changed rules: no new judge calls
        prior = prior_labels(a.out_dir)
        missing = [r["id"] for r in raw if r["id"] not in prior]
        if missing:
            raise SystemExit(f"{len(missing)} examples have no prior label")
        res = _run_prior(raw, prior, exclude)
    else:
        judge = {"split": lambda: split_http_judge(a.url), "none": no_judge,
                 "rubric": lambda: http_judge(a.url)}[a.judge]()  # fmt: skip
        res = run(raw, judge, a.workers, exclude=exclude)
    for name in ("train", "holdout", "dropped"):
        write_jsonl(a.out_dir / f"{name}.jsonl", res[name])
    (a.out_dir / "holdout.md").write_text(render_holdout(res["holdout"]), encoding="utf-8")
    (a.out_dir / "filter-stats.json").write_text(json.dumps(res["stats"], indent=2),
                                                 encoding="utf-8")  # fmt: skip
    print(json.dumps(res["stats"]))


if __name__ == "__main__":
    main()

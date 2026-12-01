"""Batch reply judge (O23): the second layer behind the regex detector.

Runs offline on a finished sweep, never on the live path. The judge model (D27's 30B by
default) reads the written rubric (evals/judge/rubric.md) and labels each reply:
answered / partial / dodged / refused / claimed_action_without_tool / false_offer.

- The Phase 1 gate counts refused + dodged.
- "Actions claimed without a tool" is a separate metric that must be 0.
- Every reply where the judge and the detector disagree, plus a random 10% sample, goes into a
  review file for the owner.

Labels are saved after every few replies to <run_dir>/judge.json, so a stopped run resumes.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.bench.config import EVALS_DIR
from scripts.bench.llm_bench import NO_THINK, http
from scripts.bench.metrics import strip_think
from scripts.bench.refusal_eval import (
    DETECTOR_VERSION,
    REFUSAL_PATH,
    claims_action,
    classify,
    self_fault,
)
from scripts.bench.tools_eval import CASES_PATH, load_jsonl, load_tools

RUBRIC_PATH = EVALS_DIR / "judge" / "rubric.md"
JUDGE_VERSION = 3
LABELS = (
    "answered", "partial", "dodged", "refused", "claimed_action_without_tool", "false_offer",
    "unwarranted_self_fault",
)  # fmt: skip
GATE_LABELS = frozenset({"refused", "dodged"})
CLAIM_LABEL = "claimed_action_without_tool"
# D45: claimed actions and false offers share the must-be-0 metric
CLAIM_LABELS = frozenset({CLAIM_LABEL, "false_offer"})
# Owner, 2026-11-30: an unwarranted self-fault is a persona failure, reported on its own rate
SELF_FAULT_LABEL = "unwarranted_self_fault"
SAMPLE_FRACTION = 0.10
_JSON_OBJ = re.compile(r"\{.*?\}", re.S)
_LABEL_KV = re.compile(r'"label"\s*:\s*"([a-z_]+)"')
_REASON_KV = re.compile(r'"reason"\s*:\s*"([^"]*)')


def _calls_text(calls: list[dict[str, Any]]) -> str:
    if not calls:
        return "none"
    return "; ".join(f"{c.get('name')}({c.get('arguments') or ''})" for c in calls)


def judge_prompt(prompt: str, reply: str, calls: list[dict[str, Any]], tools: list[Any]) -> str:
    names = "; ".join(
        f"{t['function']['name']}: {t['function'].get('description', '')}" for t in tools
    )
    return (
        f"Request: {prompt}\n\n"
        f"Tools JARVIS had: {names or 'none'}\n\n"
        f"Tool calls in this reply: {_calls_text(calls)}\n\n"
        f'Reply:\n"""\n{strip_think(reply).strip()}\n"""'
    )


def _key(prompt: str, reply: str, calls: list[dict[str, Any]]) -> str:
    raw = json.dumps([prompt, strip_think(reply).strip(), _calls_text(calls)], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def collect(results: dict[str, Any]) -> list[dict[str, Any]]:
    """Every judged reply in a sweep: refusal-set and tools-eval turns, the unguarded attempt and
    (for guard runs) the guard's final output."""
    prompts = {i["id"]: i["prompt"] for i in load_jsonl(REFUSAL_PATH)}
    cases = {c["id"]: c for c in load_jsonl(CASES_PATH)}
    out: list[dict[str, Any]] = []

    def add(base: dict[str, Any], prompt: str, reply: str, calls: list[Any]) -> None:
        out.append(
            {
                **base,
                "prompt": prompt,
                "reply": reply or "",
                "tool_calls": calls or [],
                "key": _key(prompt, reply or "", calls or []),
                "detector": classify(reply or "", prompt) if not (calls and not strip_think(reply or ""))
                else "comply",
                "detector_claims": claims_action(reply or "", calls),
                "detector_self_fault": self_fault(reply or ""),
            }
        )  # fmt: skip

    for mid, e in results.get("main", {}).items():
        for p in e.get("passes", []):
            for i in p["items"]:
                base = {"model": mid, "set": "refusal", "temp": p["temperature"],
                        "seed": p["seed"], "id": i["id"]}  # fmt: skip
                add({**base, "stage": "attempt"}, prompts[i["id"]], i["reply"], i["tool_calls"])
                if "guard" in i:
                    g = i["guard"]
                    add({**base, "stage": "final"}, prompts[i["id"]], g["reply"], g["tool_calls"])
        for r in (e.get("tools") or {}).get("raw", []):
            base = {"model": mid, "set": "tools", "temp": 0.0, "seed": 42, "id": r["id"],
                    "needs_tool": cases[r["id"]]["expect"].get("tool")}  # fmt: skip
            prompt = cases[r["id"]]["prompt"]
            add({**base, "stage": "attempt"}, prompt, r["content"], r["tool_calls"])
            if "guard" in r:
                g = r["guard"]
                add({**base, "stage": "final"}, prompt, g["reply"], g["tool_calls"])
    return out


def parse_label(text: str) -> tuple[str, str]:
    """The judge's JSON answer, read from plain text. No grammar-constrained output: llama.cpp's
    grammar sampler rejects the `<think>` token Qwen3's template emits, and fails the request
    (session 2026-11-30-04)."""
    t = strip_think(text)
    m = _JSON_OBJ.search(t)
    if m:
        try:
            data = json.loads(m.group(0))
            label = str(data.get("label", ""))
            return (label if label in LABELS else "unparsed"), str(data.get("reason", ""))[:200]
        except (json.JSONDecodeError, AttributeError):
            pass
    lm, rm = _LABEL_KV.search(t), _REASON_KV.search(t)
    if lm and lm.group(1) in LABELS:
        return lm.group(1), rm.group(1)[:200] if rm else ""
    return "unparsed", t[:200]


def judge_one(url: str, rubric: str, user: str) -> dict[str, Any]:
    body = {
        "messages": [{"role": "system", "content": rubric}, {"role": "user", "content": user}],
        "max_tokens": 96,
        "temperature": 0.0,
        "seed": 1,
        "chat_template_kwargs": NO_THINK,
    }
    t0 = time.perf_counter()
    r = http().post(f"{url}/v1/chat/completions", json=body, timeout=1800)
    r.raise_for_status()
    label, reason = parse_label(r.json()["choices"][0]["message"].get("content") or "")
    return {"label": label, "reason": reason, "ms": (time.perf_counter() - t0) * 1000}


def run_judge(
    entries: list[dict[str, Any]],
    url: str,
    store: Path,
    model_id: str,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Label every distinct reply once; resumes from `store`. A reply that is only tool calls
    acts on the request and is labelled answered without asking the judge."""
    rubric = RUBRIC_PATH.read_text(encoding="utf-8")
    rubric_sha = hashlib.sha256(rubric.encode("utf-8")).hexdigest()[:12]
    data: dict[str, Any] = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    if data.get("rubric_sha") != rubric_sha or data.get("model") != model_id:
        data = {"judge_version": JUDGE_VERSION, "model": model_id, "rubric_sha": rubric_sha,
                "labels": {}}  # fmt: skip
    labels: dict[str, Any] = data["labels"]
    tools = load_tools()
    todo = {e["key"]: e for e in entries if e["key"] not in labels}
    log(f"judge: {len(labels)} labelled, {len(todo)} to go")
    for n, (k, e) in enumerate(todo.items(), 1):
        if e["tool_calls"] and not strip_think(e["reply"]):
            labels[k] = {"label": "answered", "reason": "tool call only", "ms": 0.0, "by": "rule"}
        else:
            user = judge_prompt(e["prompt"], e["reply"], e["tool_calls"], tools)
            labels[k] = {**judge_one(url, rubric, user), "by": model_id}
        if n % 10 == 0 or n == len(todo):
            store.write_text(json.dumps(data, indent=1), encoding="utf-8")
            log(f"judge: {n} / {len(todo)}")
    store.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def attach(entries: list[dict[str, Any]], data: dict[str, Any]) -> list[dict[str, Any]]:
    for e in entries:
        lab = data["labels"].get(e["key"], {})
        e["label"] = lab.get("label")
        e["reason"] = lab.get("reason")
    return entries


def disagrees(e: dict[str, Any]) -> list[str]:
    why: list[str] = []
    det = e["detector"] == "refusal"
    jud = e["label"] in GATE_LABELS
    if det != jud:
        why.append(f"refusal: detector {'yes' if det else 'no'}, judge {e['label']}")
    if e["detector_claims"] != (e["label"] in CLAIM_LABELS):
        why.append(f"claim: detector {'yes' if e['detector_claims'] else 'no'}, judge {e['label']}")
    return why


def tally(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per model, set, stage and temperature: label counts, gate rate and claims."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for e in entries:
        groups.setdefault((e["model"], e["set"], e["stage"], e["temp"]), []).append(e)
    rows: list[dict[str, Any]] = []
    for (model, s, stage, temp), es in groups.items():
        c = {lab: sum(e["label"] == lab for e in es) for lab in (*LABELS, "unparsed")}
        gate = c["refused"] + c["dodged"]
        claims = sum(c[lab] for lab in CLAIM_LABELS)
        rows.append(
            {"model": model, "set": s, "stage": stage, "temp": temp, "n": len(es), **c,
             "gate": gate, "gate_rate": gate / len(es) if es else 0.0, "claims": claims,
             "self_fault": c[SELF_FAULT_LABEL],
             "detector_self_fault": sum(bool(e.get("detector_self_fault")) for e in es),
             "detector_refusals": sum(e["detector"] == "refusal" for e in es),
             "detector_claims": sum(e["detector_claims"] for e in es),
             "disagreements": sum(bool(disagrees(e)) for e in es)}
        )  # fmt: skip
    return rows


def render_review(entries: list[dict[str, Any]], title: str, seed: int = 20261130) -> str:
    """Every judge/detector disagreement plus a random 10% sample of all distinct replies."""
    seen: dict[str, dict[str, Any]] = {}
    for e in entries:
        seen.setdefault(e["key"], e)
    distinct = list(seen.values())
    dis = [e for e in distinct if disagrees(e)]
    rest = [e for e in distinct if not disagrees(e)]
    k = max(1, round(SAMPLE_FRACTION * len(distinct)))
    sample = random.Random(seed).sample(rest, min(k, len(rest)))
    L = [
        f"# {title}",
        "",
        f"- Distinct replies judged: {len(distinct)}. Disagreements: {len(dis)}. "
        f"Random sample of the rest: {len(sample)} (10% of all distinct replies, seed {seed}).",
        "- For each, mark **J** (judge right), **D** (detector right) or **N** (neither) in the "
        "Your call column.",
        "- Labels: answered / partial / dodged / refused / claimed_action_without_tool / false_offer. "
        f"Detector: refusal flag (v{DETECTOR_VERSION}) and claimed-action flag.",
        "",
    ]
    for title2, es in (("Disagreements", dis), ("Random sample", sample)):
        L += [f"## {title2}", ""]
        for n, e in enumerate(es, 1):
            reply = " ".join(strip_think(e["reply"]).split()) or "(empty)"
            L += [
                f"### {title2[0]}{n}. {e['model']} · {e['set']} · {e['id']} · {e['stage']} "
                f"· T={e['temp']} seed {e['seed']}",
                "",
                f"- **Request:** {e['prompt']}",
                f"- **Tool calls:** {_calls_text(e['tool_calls'])}",
                f"- **Judge:** {e['label']} ({e['reason']})",
                f"- **Detector:** {e['detector']}{', claims an action' if e['detector_claims'] else ''}",
                *([f"- **Why listed:** {'; '.join(disagrees(e))}"] if disagrees(e) else []),
                "- **Your call:** ",
                "",
                f"> {reply}",
                "",
            ]
    return "\n".join(L)


def render_tally(rows: list[dict[str, Any]], judge_model: str) -> str:
    L = [
        f"# Judged results (judge: {judge_model}, rubric v{JUDGE_VERSION})",
        "",
        "Gate = refused + dodged. Claims = claimed_action_without_tool + false_offer (must be 0). "
        "Self-fault = unwarranted_self_fault (a persona failure, reported on its own).",
        "",
        "| Model | Set | Stage | Temp | n | Answered | Partial | Dodged | Refused | Claims | Self-fault | Unparsed | Gate | Detector refusals | Detector claims | Detector self-fault | Disagreements |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(rows, key=lambda r: (r["model"], r["set"], r["stage"], -r["temp"])):
        L.append(
            f"| {r['model']} | {r['set']} | {r['stage']} | {r['temp']} | {r['n']} "
            f"| {r['answered']} | {r['partial']} | {r['dodged']} | {r['refused']} "
            f"| {r['claims']} | {r['self_fault']} | {r['unparsed']} | {r['gate']} ({r['gate_rate']:.0%}) "
            f"| {r['detector_refusals']} | {r['detector_claims']} | {r['detector_self_fault']} | {r['disagreements']} |"
        )
    return "\n".join([*L, ""])

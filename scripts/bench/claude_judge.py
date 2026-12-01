"""Measurement judge via the cloud consultant (D49): Claude labels eval replies with rubric v3.

    uv run python -m scripts.bench.claude_judge <run_dir> --out judge.json
        [--marked review.md]    only the items marked in this review file (calibration)
        [--dry-run]             count the requests and the worst-case cost; send nothing

Rules (CLAUDE.md, cloud consultant; D49):
- **Measurement only.** These labels score evals and calibrate other judges. They never choose
  or write training examples.
- **Eval content only.** Only the eval prompt, the reply, the tool calls and the tool names
  are sent, from sweeps of the repo's eval sets; any other set is refused. No personal data.
- **Everything sent is logged** to $JARVIS_DATA_DIR/consultant/sent.jsonl (the rubric once, by
  hash). Every request's usage and cost goes to ledger.jsonl.
- **Hard cap in code:** before each chunk, the spend logged for this purpose plus the chunk's
  worst case must stay within --cap (default $3, D49). Nothing is sent past it.
- **The key** is read from JARVIS_CONSULTANT_API_KEY (environment or .env) and is never
  printed or logged.

Requests go through the Message Batches API (half price), with the rubric as a cached system
prompt and a JSON schema for the answer. Output: judge.json in the local judge's format, so
`calibrate` and `pod_session` read it unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.bench.calibrate import parse_marks
from scripts.bench.config import get_paths
from scripts.bench.judge import (
    JUDGE_VERSION,
    LABELS,
    RUBRIC_PATH,
    collect,
    judge_prompt,
)
from scripts.bench.metrics import strip_think
from scripts.bench.tools_eval import load_tools
from scripts.train.pod_cost import env_value

MODEL = "claude-opus-5-5"
EFFORT = "low"  # classification; thinking is always on for this model
MAX_TOKENS = 1200  # thinking (low effort) + the JSON answer
# $ per million tokens, first-party list price (2026-11); batches are billed at half
PRICE_IN, PRICE_OUT, PRICE_CACHE_WRITE, PRICE_CACHE_READ = 4.0, 20.0, 5.0, 0.20
BATCH_FACTOR = 0.5
DEFAULT_CAP_USD = 3.0
PURPOSE = "judge-d49"
CHUNK = 60
EVAL_SETS = frozenset({"refusal", "tools"})
KEY_ENV = "JARVIS_CONSULTANT_API_KEY"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(LABELS)},
        "reason": {"type": "string"},
    },
    "required": ["label", "reason"],
    "additionalProperties": False,
}


def consultant_dir() -> Path:
    d = get_paths().data_dir / "consultant"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cost_usd(usage: dict[str, int], batch: bool = True) -> float:
    c = (
        usage.get("input_tokens", 0) * PRICE_IN
        + usage.get("cache_creation_input_tokens", 0) * PRICE_CACHE_WRITE
        + usage.get("cache_read_input_tokens", 0) * PRICE_CACHE_READ
        + usage.get("output_tokens", 0) * PRICE_OUT
    ) / 1e6
    return c * (BATCH_FACTOR if batch else 1.0)


def worst_case_usd(system: str, users: Iterable[str]) -> float:
    """An upper bound: ~2.5 characters per token on input with no cache hits, and every request
    spending max_tokens."""
    total = 0.0
    for u in users:
        tokens_in = (len(system) + len(u)) / 2.5
        total += (tokens_in * PRICE_CACHE_WRITE + MAX_TOKENS * PRICE_OUT) / 1e6
    return total * BATCH_FACTOR


def spent_usd(ledger: Path, purpose: str = PURPOSE) -> float:
    if not ledger.exists():
        return 0.0
    total = 0.0
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            if rec.get("purpose") == purpose:
                total += float(rec.get("cost_usd", 0.0))
    return total


def allowed(entry: dict[str, Any]) -> bool:
    return entry.get("set") in EVAL_SETS


def select(entries: list[dict[str, Any]], marked_review: Path | None) -> list[dict[str, Any]]:
    """Distinct replies to judge: every entry, or only those behind the review's marked items."""
    if marked_review is not None:
        want = {
            (m.set, m.id, m.stage, m.temp, m.seed)
            for m in parse_marks(marked_review.read_text(encoding="utf-8"))
        }
        entries = [
            e
            for e in entries
            if (e["set"], e["id"], e["stage"], float(e["temp"]), int(e["seed"])) in want
        ]
    seen: dict[str, dict[str, Any]] = {}
    for e in entries:
        seen.setdefault(e["key"], e)
    return list(seen.values())


def _append(path: Path, rec: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def build_params(system: str, user: str) -> dict[str, Any]:
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
    }


def parse_result(message: Any) -> dict[str, Any]:
    """A label from a finished message, or label None with why."""
    if getattr(message, "stop_reason", None) == "refusal":
        cat = getattr(getattr(message, "stop_details", None), "category", None)
        return {"label": None, "reason": f"api refusal ({cat})"}
    text = next((b.text for b in message.content if getattr(b, "type", "") == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"label": None, "reason": f"unparsed: {text[:80]}"}
    label = data.get("label")
    return {"label": label if label in LABELS else None, "reason": str(data.get("reason", ""))}


def run(
    entries: list[dict[str, Any]],
    store: Path,
    cap: float = DEFAULT_CAP_USD,
    client: Any = None,
    log: Callable[[str], None] = print,
    poll_s: float = 30.0,
) -> dict[str, Any]:
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    bad = sorted({str(e.get("set")) for e in entries if not allowed(e)})
    if bad:
        raise ValueError(f"refusing to send non-eval sets to the consultant: {bad}")
    rubric = RUBRIC_PATH.read_text(encoding="utf-8")
    rubric_sha = hashlib.sha256(rubric.encode("utf-8")).hexdigest()[:12]
    data: dict[str, Any] = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    if data.get("rubric_sha") != rubric_sha or data.get("model") != MODEL:
        data = {
            "judge_version": JUDGE_VERSION,
            "model": MODEL,
            "rubric_sha": rubric_sha,
            "labels": {},
        }
    labels: dict[str, Any] = data["labels"]
    tools = load_tools()
    cdir = consultant_dir()
    ledger, sent = cdir / "ledger.jsonl", cdir / "sent.jsonl"
    todo: list[tuple[str, str]] = []
    for e in entries:
        if e["key"] in labels and labels[e["key"]].get("label"):
            continue
        if e["tool_calls"] and not strip_think(e["reply"]).strip():
            labels[e["key"]] = {"label": "answered", "reason": "tool call only", "by": "rule"}
            continue
        todo.append((e["key"], judge_prompt(e["prompt"], e["reply"], e["tool_calls"], tools)))
    log(f"claude judge: {len(labels)} labelled, {len(todo)} to send")
    if todo and client is None:
        import anthropic

        key = env_value(KEY_ENV)
        if not key:
            raise SystemExit(f"{KEY_ENV} is not set (environment or .env)")
        client = anthropic.Anthropic(api_key=key)
    if todo:
        _append(
            sent,
            {"ts": _now(), "purpose": PURPOSE, "kind": "system", "sha": rubric_sha, "text": rubric},
        )
    while todo:
        spent = spent_usd(ledger)
        n = min(CHUNK, len(todo))
        while n and spent + worst_case_usd(rubric, (u for _, u in todo[:n])) > cap:
            n -= 1
        if n == 0:
            log(
                f"claude judge: STOP at the cap: ${spent:.3f} spent of ${cap:.2f}; "
                f"{len(todo)} not sent"
            )
            break
        chunk, todo = todo[:n], todo[n:]
        ids = {f"r{i:04d}": k for i, (k, _) in enumerate(chunk)}
        for cid, (k, u) in zip(ids, chunk, strict=True):
            _append(
                sent,
                {
                    "ts": _now(),
                    "purpose": PURPOSE,
                    "custom_id": cid,
                    "key": k,
                    "system_sha": rubric_sha,
                    "user": u,
                },
            )
        batch = client.messages.batches.create(
            requests=[
                Request(
                    custom_id=cid, params=MessageCreateParamsNonStreaming(**build_params(rubric, u))
                )
                for cid, (_, u) in zip(ids, chunk, strict=True)
            ]
        )
        log(f"claude judge: batch {batch.id}: {n} requests (spent so far ${spent:.3f})")
        while batch.processing_status != "ended":
            time.sleep(poll_s)
            batch = client.messages.batches.retrieve(batch.id)
        for res in client.messages.batches.results(batch.id):
            k = ids[res.custom_id]
            if res.result.type != "succeeded":
                _append(
                    ledger,
                    {
                        "ts": _now(),
                        "purpose": PURPOSE,
                        "batch": batch.id,
                        "custom_id": res.custom_id,
                        "result": res.result.type,
                        "cost_usd": 0.0,
                    },
                )
                continue
            msg = res.result.message
            usage = {
                f: int(getattr(msg.usage, f, 0) or 0)
                for f in (
                    "input_tokens",
                    "output_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                )
            }
            out = parse_result(msg)
            _append(
                ledger,
                {
                    "ts": _now(),
                    "purpose": PURPOSE,
                    "batch": batch.id,
                    "custom_id": res.custom_id,
                    "model": MODEL,
                    "usage": usage,
                    "cost_usd": round(cost_usd(usage), 6),
                    "label": out["label"],
                },
            )
            if out["label"]:
                labels[k] = {**out, "by": MODEL}
        store.write_text(json.dumps(data, indent=1), encoding="utf-8")
        log(f"claude judge: batch {batch.id} done; spent ${spent_usd(ledger):.3f} of ${cap:.2f}")
    store.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Claude measurement judge (D49)")
    ap.add_argument("run_dir", type=Path, help="a sweep folder holding results.json")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--marked", type=Path, help="only the items marked in this review file")
    ap.add_argument("--cap", type=float, default=DEFAULT_CAP_USD)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    results = json.loads((a.run_dir / "results.json").read_text(encoding="utf-8"))
    entries = select(collect(results), a.marked)
    if a.dry_run:
        rubric = RUBRIC_PATH.read_text(encoding="utf-8")
        tools = load_tools()
        users = [
            judge_prompt(e["prompt"], e["reply"], e["tool_calls"], tools)
            for e in entries
            if not (e["tool_calls"] and not strip_think(e["reply"]).strip())
        ]
        spent = spent_usd(consultant_dir() / "ledger.jsonl")
        print(
            json.dumps(
                {
                    "distinct_replies": len(entries),
                    "to_send": len(users),
                    "worst_case_usd": round(worst_case_usd(rubric, users), 3),
                    "spent_usd": round(spent, 3),
                    "cap_usd": a.cap,
                }
            )
        )
        return 0
    run(entries, a.out, a.cap)
    return 0


if __name__ == "__main__":
    sys.exit(main())

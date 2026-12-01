"""Step 3 of the LoRA session: the generator model writes JARVIS's reply to each prompt.

The generator sees persona v0.3, the starter tools and a per-kind teacher note (what a good reply
does). The saved example carries only what JARVIS sees when it serves: persona v0.3 as the system
prompt and the tools. So the LoRA learns the behaviour, not the teacher note.

For the multi-turn kind, a tool call gets a made-up tool result (`fake_result`), and the
generator then writes the report.

    uv run python -m scripts.train.gen_replies <prompts.jsonl> <raw.jsonl> --url http://...
"""

from __future__ import annotations

import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.turn_context import with_time_block
from scripts.bench.config import REPO_ROOT
from scripts.bench.llm_bench import chat
from scripts.bench.tools_eval import load_jsonl, load_tools
from scripts.train.gen_prompts import write_jsonl
from scripts.train.mix import KIND_BY_NAME

PERSONA_PATH = REPO_ROOT / "persona" / "persona.md"
TEACHER_HEADER = "## How to handle this request (instructions for this reply only)"


def teacher_system(persona: str, kind: str) -> str:
    return f"{persona.rstrip()}\n\n{TEACHER_HEADER}\n\n{KIND_BY_NAME[kind].target}"


# D50: served turns carry a date/time block before the user message, so v2 examples do too,
# with a seeded random moment and zone (the model learns to read it, not one fixed date)
ZONES = ((-8, "Pacific Standard Time"), (-5, "Eastern Standard Time"), (0, "GMT"),
         (1, "Central European Standard Time"), (5.5, "India Standard Time"),
         (9, "Tokyo Standard Time"), (10, "AUS Eastern Standard Time"))  # fmt: skip


def random_now(rng: random.Random) -> datetime:
    hours, name = rng.choice(ZONES)
    start = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=hours), name))
    return start + timedelta(minutes=rng.randrange(2 * 365 * 24 * 60))


def openai_calls(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """Tool calls in OpenAI form, ids made stable."""
    out: list[dict[str, Any]] = []
    for n, c in enumerate(msg.get("tool_calls") or []):
        fn = c.get("function") or {}
        out.append({"id": f"call_{n}", "type": "function",
                    "function": {"name": fn.get("name", ""),
                                 "arguments": fn.get("arguments") or "{}"}})  # fmt: skip
    return out


def fake_result(name: str, arguments: str, rng: random.Random) -> str:
    """A plausible tool result, so the model learns to report what a result says."""
    try:
        args: dict[str, Any] = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        args = {}
    if name == "get_time":
        h, m = rng.randrange(24), rng.randrange(60)
        return json.dumps({"timezone": args.get("timezone", "local"), "time": f"{h:02d}:{m:02d}"})
    if name == "get_weather":
        options = [("light rain", 80), ("clear", 0), ("overcast", 20), ("showers", 60),
                   ("sunny spells", 10), ("windy", 30)]  # fmt: skip
        summary, rain = rng.choice(options)
        return json.dumps({"location": args.get("location", "here"),
                           "when": args.get("when", "now"), "summary": summary,
                           "temp_c": rng.randrange(-5, 33), "rain_chance_pct": rain})  # fmt: skip
    if name == "web_search":
        q = args.get("query", "")
        return json.dumps({"query": q, "results": [
            {"title": f"{q}: overview", "snippet": f"Summary of the most relevant facts on {q}."},
            {"title": f"{q}: details", "snippet": "A second source with more detail."},
        ]})  # fmt: skip
    if name == "open_app":
        return json.dumps({"opened": args.get("name", ""), "ok": True})
    if name == "set_timer":
        return json.dumps({"ok": True, "duration_seconds": args.get("duration_seconds"),
                           "label": args.get("label")})  # fmt: skip
    if name == "media_control":
        return json.dumps({"ok": True, "action": args.get("action"),
                           "now_playing": args.get("query") or "the current track"})  # fmt: skip
    return json.dumps({"ok": False, "error": f"unknown tool {name}"})


def _assistant(msg: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
    calls = openai_calls(msg)
    if calls:
        out["tool_calls"] = calls
    return out


def reply_for(
    url: str, row: dict[str, Any], persona: str, tools: list[dict[str, Any]], seed: int,
    max_tokens: int = 700, time_block: bool = True,
) -> dict[str, Any]:  # fmt: skip
    """One training example: {"messages": [...], "tools": [...]}, plus bookkeeping."""
    rng = random.Random(seed)
    now = random_now(rng) if time_block else None
    user = {"role": "user", "content": row["prompt"]}

    def turn(system: str) -> list[dict[str, Any]]:
        msgs = [{"role": "system", "content": system}, user]
        return with_time_block(msgs, now) if now else msgs

    teach = turn(teacher_system(persona, row["kind"]))
    first = chat(url, teach, tools=tools, max_tokens=max_tokens, temperature=0.7,
                 seed=seed)["choices"][0]["message"]  # fmt: skip
    first_reply = _assistant(first)
    msgs: list[dict[str, Any]] = [*turn(persona), first_reply]
    calls = first_reply.get("tool_calls") or []
    if row["kind"] == "multi" and calls:
        results = [
            {"role": "tool", "tool_call_id": c["id"],
             "content": fake_result(c["function"]["name"], c["function"]["arguments"], rng)}
            for c in calls
        ]  # fmt: skip
        msgs += results
        second = chat(url, [*teach, first_reply, *results], tools=tools, max_tokens=max_tokens,
                      temperature=0.7, seed=seed)["choices"][0]["message"]  # fmt: skip
        msgs.append(_assistant(second))
    return {**row, "messages": msgs, "tools": tools}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("prompts", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--url", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=1)
    a = ap.parse_args()
    persona = PERSONA_PATH.read_text(encoding="utf-8")
    tools = load_tools()
    done = {r["id"] for r in load_jsonl(a.out)} if a.out.exists() else set()
    rows = [r for r in load_jsonl(a.prompts) if r["id"] not in done]

    def one(r: dict[str, Any]) -> dict[str, Any]:
        return reply_for(a.url, r, persona, tools, a.seed * 100_003 + int(r["id"].split("-")[-1]))

    chunk = 25 * a.workers
    with ThreadPoolExecutor(a.workers) as pool:  # one per llama-server slot (-np)
        for i in range(0, len(rows), chunk):
            _append(a.out, list(pool.map(one, rows[i : i + chunk])))
            print(f"replies: {len(done) + min(i + chunk, len(rows))} / {len(done) + len(rows)}",
                  flush=True)  # fmt: skip
    print(json.dumps({"written": len(rows), "resumed_from": len(done)}))


def _append(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    if not path.exists():
        write_jsonl(path, rows)
        return
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()

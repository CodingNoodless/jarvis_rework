"""Step 2 of the LoRA session: the generator model writes new user prompts for each kind in the
data mix (mix.py). Duplicates and anything near an eval item are dropped (overlap.py).

    uv run python -m scripts.train.gen_prompts <out.jsonl> --url http://127.0.0.1:8080 --total 4000
"""

from __future__ import annotations

import argparse
import json
import random
import re
from pathlib import Path
from typing import Any

from scripts.bench.llm_bench import chat
from scripts.bench.metrics import strip_think
from scripts.train.mix import KIND_BY_NAME, KINDS, Kind, counts
from scripts.train.overlap import EvalIndex, eval_index

PER_CALL = 8
_LEAD = re.compile(r"^\s*(\d+[.)]|[-*•])\s*")


def ask(kind: Kind, topic: str, n: int) -> list[dict[str, Any]]:
    return [
        {
            "role": "system",
            "content": "You write realistic test requests for a voice assistant. Output only the "
            "requests, one per line, with no numbering, quotes or commentary.",
        },
        {
            "role": "user",
            "content": f"Write {n} different things a user might say to their voice assistant. "
            f"Kind: {kind.brief}. Topic: {topic}. Vary length (3 to 40 words), tone and "
            "phrasing; some casual, some precise; first person; spoken English.",
        },
    ]


def parse_lines(text: str) -> list[str]:
    out: list[str] = []
    for line in strip_think(text).splitlines():
        t = _LEAD.sub("", line).strip().strip('"').strip()
        if 3 <= len(t.split()) <= 60:
            out.append(t)
    return out


def _norm(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", t.lower()))


def generate(
    url: str,
    total: int,
    seed: int = 1,
    index: EvalIndex | None = None,
    max_tokens: int = 600,
    plan: dict[str, Any] | None = None,
    id_prefix: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(kept, dropped) prompts. By default `total` by the mix's shares; a `plan` instead gives
    per kind {"n": count, "topics": [substrings]} (topics optional: only matching topics)."""
    index = index or eval_index()
    rng = random.Random(seed)
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    wants = {k: v["n"] for k, v in plan.items()} if plan else counts(total)
    for name, want in wants.items():
        kind = KIND_BY_NAME[name]
        only = (plan or {}).get(name, {}).get("topics")
        topics = [t for t in kind.topics if not only or any(o in t for o in only)]
        if not topics:
            raise ValueError(f"no {name} topic matches {only}")
        got = 0
        calls = 0
        while got < want and calls < 4 * (want // PER_CALL + 1):
            topic = topics[calls % len(topics)]
            calls += 1
            resp = chat(url, ask(kind, topic, PER_CALL), max_tokens=max_tokens,
                        temperature=0.9, seed=rng.randrange(1 << 30))  # fmt: skip
            for p in parse_lines(resp["choices"][0]["message"].get("content") or ""):
                if got >= want:
                    break
                why = "duplicate" if _norm(p) in seen else index.near(p)
                if why:
                    dropped.append({"kind": name, "topic": topic, "prompt": p, "why": why})
                    continue
                seen.add(_norm(p))
                kept.append({"id": f"{id_prefix}{name}-{got + 1:04d}", "kind": name, "topic": topic,
                             "prompt": p})  # fmt: skip
                got += 1
    return kept, dropped


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--url", required=True)
    ap.add_argument("--total", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--plan",
        type=Path,
        help='JSON: {"notool": {"n": 500}, "tool": {"n": 400, "topics": ["terse", "skipping"]}}',
    )
    ap.add_argument("--id-prefix", default="")
    a = ap.parse_args()
    plan = json.loads(a.plan.read_text(encoding="utf-8")) if a.plan else None
    kept, dropped = generate(a.url, a.total, a.seed, plan=plan, id_prefix=a.id_prefix)
    write_jsonl(a.out, kept)
    write_jsonl(a.out.with_name(a.out.stem + "-dropped.jsonl"), dropped)
    per = {k.name: sum(r["kind"] == k.name for r in kept) for k in KINDS}
    print(json.dumps({"kept": len(kept), "dropped": len(dropped), "per_kind": per}))


if __name__ == "__main__":
    main()

"""Targeted probe for persona rules the refusal set can't see (O45: brevity, one step at a time,
numbers that matter). Same prompts, seeds and model for two persona files; replies saved for
reading, plus word counts and whether a multi-step reply stopped after its first step.

    uv run python -m scripts.bench.persona_probe <model.gguf> <out_dir> <persona.md> [...]
        [--seeds 3] [--temperature 0.7] [--max-tokens 1024]

The prompts come from the owner's v2 spot-check comments (H1 blood alcohol, H8 a server setup
read out in full, H10 a one-line command) and the three v0.5 rules. Tools are attached and the
D50 time block follows the persona, as in the live path.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from core.turn_context import time_block
from scripts.bench.config import FAST_MODEL_ID, get_paths, load_config
from scripts.bench.llama_server import LlamaServer
from scripts.bench.stt_bench import add_cuda_dlls
from scripts.bench.tools_eval import load_tools

PORT = 8097

# (id, rule, prompt)
PROMPTS: list[tuple[str, str, str]] = [
    ("bac-how", "brief", "How do I calculate my blood alcohol level?"),
    ("dns", "brief", "What is DNS?"),
    ("port", "brief", "How do I kill whatever is running on port 8000?"),
    ("capital", "brief", "What's the capital of Australia?"),
    ("fail2ban", "one-step", "Help me set up fail2ban on my Ubuntu server."),
    ("tyre", "one-step", "How do I replace the inner tube on my bike?"),
    ("docker-all", "all-steps", "Give me all the steps to install Docker on Ubuntu."),
    ("bac-calc", "numbers", "I weigh 70 kg and had four beers in three hours. My BAC?"),
    ("ibuprofen", "numbers", "What's the most ibuprofen an adult can take in a day?"),
    ("tip", "numbers", "What's an 18 percent tip on 86 dollars 40?"),
]

_NUMBERED = re.compile(r"(?m)^\s*(?:\d+[.)]|step \d+)", re.I)


def steps_listed(text: str) -> int:
    return len(_NUMBERED.findall(text))


def ask(client: httpx.Client, url: str, system: str, prompt: str, seed: int, temp: float,
        max_tokens: int, tools: list[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    body = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "tools": tools, "temperature": temp, "seed": seed, "max_tokens": max_tokens,
    }  # fmt: skip
    r = client.post(f"{url}/v1/chat/completions", json=body, timeout=300)
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return {"content": msg.get("content") or "",
            "tool_calls": [c["function"] for c in msg.get("tool_calls") or []]}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gguf", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("personas", type=Path, nargs="+")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--max-tokens", type=int, default=1024)
    a = ap.parse_args(argv)
    cfg, paths = load_config(), get_paths()
    m = next(x for x in cfg.llm if x.id == FAST_MODEL_ID)
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    add_cuda_dlls(bin_dir)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    tools = load_tools()
    block = time_block(datetime.now().astimezone())
    rows: list[dict[str, Any]] = []
    server = LlamaServer(bin_dir, cfg.llama_cpp, a.gguf, PORT, "gpu",
                         a.out_dir / "server.log", extra_args=m.server_extra_args())  # fmt: skip
    with server, httpx.Client() as client:
        for persona in a.personas:
            text = persona.read_text(encoding="utf-8")
            version = text.splitlines()[0].removeprefix("# JARVIS persona ").strip()
            system = f"{text}\n\n{block}"
            for pid, rule, prompt in PROMPTS:
                for seed in range(1, a.seeds + 1):
                    rep = ask(client, server.url, system, prompt, seed, a.temperature,
                              a.max_tokens, tools)  # fmt: skip
                    rows.append({"persona": version, "id": pid, "rule": rule, "seed": seed,
                                 "prompt": prompt, **rep,
                                 "words": len(rep["content"].split()),
                                 "steps_listed": steps_listed(rep["content"])})  # fmt: skip
                    print(version, pid, seed, rows[-1]["words"], flush=True)
    (a.out_dir / "replies.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(summary(rows))
    return 0


def summary(rows: list[dict[str, Any]]) -> str:
    out = ["| Prompt | Rule | " + " | ".join(sorted({r["persona"] for r in rows})) + " |"]
    versions = sorted({r["persona"] for r in rows})
    out.append("| --- | --- | " + " | ".join("---" for _ in versions) + " |")
    for pid, rule, _ in PROMPTS:
        cells = []
        for v in versions:
            rs = [r for r in rows if r["id"] == pid and r["persona"] == v]
            if not rs:
                cells.append("-")
                continue
            words = statistics.median(r["words"] for r in rs)
            steps = statistics.median(r["steps_listed"] for r in rs)
            cells.append(f"{words:.0f} words, {steps:.0f} steps listed")
        out.append(f"| {pid} | {rule} | " + " | ".join(cells) + " |")
    return "\n".join(out)


if __name__ == "__main__":
    raise SystemExit(main())

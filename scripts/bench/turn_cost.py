"""D50: first-token cost of the per-turn date/time block on the voice path.

    uv run python -m scripts.bench.turn_cost [--reps 10] [--out FILE] [--lora ADAPTER.gguf]
        [--model MERGED.gguf]

With --lora the fast model is served with that adapter (as on the pod); with --model a GGUF
(e.g. an adapter merged into the fast model, merge_adapter.py) replaces the fast model's file.
Both are for an adapter's cached first-token check (D43 / session 2 acceptance).

Fast model (D37) on the GPU, persona/persona.md plus the starter tool schemas, as in the persona
v0.4 cost check (D47). Compares a voice turn without the block and with it, just before the user
message (core.turn_context.with_time_block), with the prefix cached (the live path) and cold. It
also renders one prompt through the server's chat template, to show where the block lands.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from core.turn_context import time_block, with_time_block
from scripts.bench.config import FAST_MODEL_ID, REPO_ROOT, get_paths, load_config
from scripts.bench.download import fetch_llm
from scripts.bench.llama_server import LlamaServer
from scripts.bench.llm_bench import VOICE_TURNS, chat_stream, http
from scripts.bench.metrics import summarize
from scripts.bench.stt_bench import add_cuda_dlls
from scripts.bench.tools_eval import load_tools

PORT = 8097


def measure(url: str, system: str, tools: list[Any], reps: int) -> dict[str, Any]:
    sys_msg = {"role": "system", "content": system}
    now = datetime.now().astimezone()
    out: dict[str, Any] = {}
    for name, block in (("without", False), ("with_block", True)):

        def turn(i: int, block: bool = block) -> list[dict[str, Any]]:
            msgs = [sys_msg, {"role": "user", "content": VOICE_TURNS[i % len(VOICE_TURNS)]}]
            return with_time_block(msgs, now) if block else msgs

        chat_stream(url, turn(0), tools=tools, max_tokens=8)  # warm: caches persona + tools
        cached = [chat_stream(url, turn(i), tools=tools, max_tokens=24) for i in range(reps)]
        cold = [
            chat_stream(url, turn(i), tools=tools, max_tokens=24, cache_prompt=False)
            for i in range(reps)
        ]
        out[name] = {
            "prompt_tokens": cold[0].timings.get("prompt_n"),
            "ttft_cached_ms": summarize([x.ttft_ms for x in cached if x.ttft_ms is not None]),
            "ttft_cold_ms": summarize([x.ttft_ms for x in cold if x.ttft_ms is not None]),
            "sample_reply": cached[0].content[:120],
        }
    return out


def render(url: str, system: str, tools: list[Any]) -> str:
    msgs = with_time_block(
        [{"role": "system", "content": system}, {"role": "user", "content": "What year is it?"}],
        datetime.now().astimezone(),
    )
    r = http().post(f"{url}/apply-template", json={"messages": msgs, "tools": tools}, timeout=60)
    r.raise_for_status()
    return r.json().get("prompt", "")


PROBE = "Look up who won the Monaco Grand Prix this year."


def probe(url: str, system: str, tools: list[Any]) -> dict[str, Any]:
    """The O35 case: does the search query carry the current year, without and with the block?"""
    now = datetime.now().astimezone()
    out: dict[str, Any] = {}
    for name, block in (("without", False), ("with_block", True)):
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": PROBE}]
        body = {
            "messages": with_time_block(msgs, now) if block else msgs,
            "tools": tools,
            "max_tokens": 96,
            "temperature": 0.0,
            "seed": 1,
        }
        r = http().post(f"{url}/v1/chat/completions", json=body, timeout=120)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = [c["function"] for c in msg.get("tool_calls") or []]
        out[name] = {"tool_calls": calls, "has_current_year": str(now.year) in json.dumps(calls)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--lora", type=Path, help="serve the fast model with this LoRA adapter")
    ap.add_argument("--model", type=Path, help="serve this GGUF instead of the fast model")
    a = ap.parse_args(argv)
    cfg, paths = load_config(), get_paths()
    m = next(x for x in cfg.llm if x.id == FAST_MODEL_ID)
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    add_cuda_dlls(bin_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = a.out or paths.bench / f"{stamp}-time-block-cost.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    system = (REPO_ROOT / "persona" / "persona.md").read_text(encoding="utf-8")
    tools = load_tools()
    server = LlamaServer(
        bin_dir,
        cfg.llama_cpp,
        a.model or fetch_llm(paths, m),
        PORT,
        "gpu",
        out.with_suffix(".server.log"),
        extra_args=(*m.server_extra_args(), *(("--lora", str(a.lora)) if a.lora else ())),
    )
    with server:
        prompt = render(server.url, system, tools)
        result = {
            "model": (a.model.name if a.model else m.id) + ("+" + a.lora.name if a.lora else ""),
            "block_example": time_block(datetime.now().astimezone()),
            "reps": a.reps,
            "runs": measure(server.url, system, tools, a.reps),
            "probe": probe(server.url, system, tools),
            "rendered_tail": prompt[-600:],
        }
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rendered_tail"}, indent=1))
    print("--- rendered prompt tail ---")
    print(result["rendered_tail"])
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

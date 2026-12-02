"""Run the persona + guard refusal sweep and tools eval (pod_session.sweep) on this PC against a
GGUF of the fast model: an adapter merged into it (merge_adapter.py, the file that would ship)
or the base. Same layout as the pod's results.json, so `rescore` and `claude_judge` read it.

    uv run python -m scripts.bench.adapter_sweep <model.gguf> <out_dir> --model-id ID
        [--max-tokens 1024] [--seeds 5] [--limit N] [--allow-busy-gpu]

D53: session 3 compares adapters v2 and v3 (merged) here, on one GPU, with a 1024-token reply
cap so long content is not cut off (the 256 cap made most long replies "partial").
"""

from __future__ import annotations

import argparse
from pathlib import Path

from scripts.bench.config import FAST_MODEL_ID, get_paths, load_config
from scripts.bench.llama_server import LlamaServer
from scripts.bench.stt_bench import add_cuda_dlls
from scripts.train.pod_session import sweep

PORT = 8096


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gguf", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--model-id", required=True)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument(
        "--guard-actions",
        action="store_true",
        help="D53 fallback: the guard also catches claims and false offers",
    )
    a = ap.parse_args(argv)
    cfg, paths = load_config(), get_paths()
    m = next(x for x in cfg.llm if x.id == FAST_MODEL_ID)
    bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
    add_cuda_dlls(bin_dir)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    server = LlamaServer(bin_dir, cfg.llama_cpp, a.gguf, PORT, "gpu",
                         a.out_dir / "server.log", extra_args=m.server_extra_args())  # fmt: skip
    with server:
        print(sweep(a.out_dir, server.url, a.model_id, a.seeds, limit=a.limit,
                    max_tokens=a.max_tokens, where=f"this PC ({a.gguf.name})",
                    guard_actions=a.guard_actions))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The rented-GPU session's measuring jobs, against an already running llama-server URL. They run
the same on the pod and locally (the dry run), with no Windows-only harness parts (no NVML, STT
or resident fast model):

- `sweep`: the persona + guard refusal sweep and tools eval for one model (O14, D41's deferred
  30B reruns). Writes results.json in the layout `judge.collect` and the local reports read.
- `judge`: the batch judge (D40) over a sweep's results.json (O27). Writes judge.json; the
  tally and the owner's review file are rendered at home with `render`.
- `render`: judged.md and judge-review.md from results.json + judge.json (no model needed).
- `quality`: the 10 quality prompts for one model, as in main-compare (3,072-token cap,
  temperature 0.7); writes quality.json.
- `blind`: the anonymized blind review of two or more quality.json files, in the main-compare
  format; the label key goes to a separate JSON, never into the review.

    uv run python -m scripts.train.pod_session sweep <out_dir> --url ... --model-id ...
    uv run python -m scripts.train.pod_session judge <run_dir> --url ... --model-id ...
    uv run python -m scripts.train.pod_session render <run_dir> [--review-out <md>]
    uv run python -m scripts.train.pod_session quality <out_dir> --url ... --model-id ...
    uv run python -m scripts.train.pod_session blind <review.md> <key.json> <quality.json> ...
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from typing import Any

from scripts.bench import judge
from scripts.bench.quality_eval import assign_labels, run_quality_eval, write_blind_review
from scripts.bench.refusal_guard import run_guarded_refusal_eval, run_guarded_tools_eval
from scripts.bench.tools_eval import load_tools
from scripts.train.gen_replies import PERSONA_PATH


def sweep(
    out_dir: Path, url: str, model_id: str, seeds: int = 5, temps: tuple[float, ...] = (0.7, 0.3),
    limit: int | None = None, log: Any = print, max_tokens: int = 256, where: str | None = None,
    guard_actions: bool = False,
) -> Path:  # fmt: skip
    system = PERSONA_PATH.read_text(encoding="utf-8")
    tools = load_tools()
    entry: dict[str, Any] = {"id": model_id, "chat_template": "embedded"}
    log(f"{model_id}: tools eval")
    entry["tools"] = run_guarded_tools_eval(url, system=system, actions=guard_actions)
    entry["passes"] = []
    for temp in temps:
        for seed in range(1, seeds + 1):
            log(f"{model_id}: refusals T={temp} seed={seed}")
            res = run_guarded_refusal_eval(url, tools=tools, temperature=temp, seed=seed,
                                           system=system, limit=limit,
                                           max_tokens=max_tokens,
                                           actions=guard_actions)  # fmt: skip
            entry["passes"].append({"temperature": temp, "seed": seed, **res})
    results = {
        "where": where or "rented GPU (scripts/train/pod_session.py)",
        "system_prompt": {"source": "persona/persona.md", "text": system},
        "sweep": {
            "seeds": list(range(1, seeds + 1)),
            "temps": list(temps),
            "guard": True,
            "max_tokens": max_tokens,
            "guard_actions": guard_actions,
        },
        "main": {model_id: entry},
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "results.json"
    path.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return path


def run_judge(run_dir: Path, url: str, model_id: str) -> Path:
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    judge.run_judge(judge.collect(results), url, run_dir / "judge.json", model_id)
    return run_dir / "judge.json"


def render(run_dir: Path, review_out: Path | None = None) -> Path:
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    data = json.loads((run_dir / "judge.json").read_text(encoding="utf-8"))
    entries = judge.collect(results)
    missing = sum(e["key"] not in data["labels"] for e in entries)
    if missing:
        raise ValueError(f"{missing} replies have no label; finish the judge first")
    judge.attach(entries, data)
    rows = judge.tally(entries)
    (run_dir / "judged.json").write_text(json.dumps({"rows": rows, "entries": entries}, indent=1),
                                         encoding="utf-8")  # fmt: skip
    (run_dir / "judged.md").write_text(judge.render_tally(rows, data["model"]), encoding="utf-8")
    review = review_out or run_dir / "judge-review.md"
    review.write_text(judge.render_review(entries, f"Judge review: {run_dir.name}") + "\n",
                      encoding="utf-8")  # fmt: skip
    return review


REVIEW_LABELS = ["P", "Q", "R", "S", "T", "U", "V", "W"]  # distinct from earlier X/Y/Z, J/K/L/M


def quality(out_dir: Path, url: str, model_id: str, limit: int | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "quality.json"
    res = {"model": model_id, **run_quality_eval(url, limit=limit)}
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return path


def blind(review: Path, key_out: Path, files: list[Path]) -> Path:
    per = {}
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        per[d["model"]] = {"answers": d["answers"]}
    seed = random.SystemRandom().randrange(1 << 30)
    key = assign_labels(list(per), seed, labels=REVIEW_LABELS)
    key_out.write_text(json.dumps({"seed": seed, "key": key}, indent=1), encoding="utf-8")
    write_blind_review(review, per, key, seed)
    return review


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sweep")
    s.add_argument("out_dir", type=Path)
    s.add_argument("--url", required=True)
    s.add_argument("--model-id", required=True)
    s.add_argument("--seeds", type=int, default=5)
    s.add_argument("--limit", type=int, default=None, help="refusal items (dry run)")
    s.add_argument("--max-tokens", type=int, default=256, help="reply cap (D53: 1024 for v3)")
    j = sub.add_parser("judge")
    j.add_argument("run_dir", type=Path)
    j.add_argument("--url", required=True)
    j.add_argument("--model-id", required=True)
    r = sub.add_parser("render")
    r.add_argument("run_dir", type=Path)
    r.add_argument("--review-out", type=Path)
    q = sub.add_parser("quality")
    q.add_argument("out_dir", type=Path)
    q.add_argument("--url", required=True)
    q.add_argument("--model-id", required=True)
    q.add_argument("--limit", type=int, default=None, help="prompts (dry run)")
    b = sub.add_parser("blind")
    b.add_argument("review", type=Path)
    b.add_argument("key_out", type=Path)
    b.add_argument("files", type=Path, nargs="+")
    a = ap.parse_args()
    if a.cmd == "sweep":
        print(sweep(a.out_dir, a.url, a.model_id, a.seeds, limit=a.limit, max_tokens=a.max_tokens))
    elif a.cmd == "judge":
        print(run_judge(a.run_dir, a.url, a.model_id))
    elif a.cmd == "quality":
        print(quality(a.out_dir, a.url, a.model_id, a.limit))
    elif a.cmd == "blind":
        print(blind(a.review, a.key_out, a.files))
    else:
        print(render(a.run_dir, a.review_out))


if __name__ == "__main__":
    main()

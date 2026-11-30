"""Main-model quality: open-ended answers, anonymized for blind human ranking."""

from __future__ import annotations

import random
import string
from pathlib import Path
from typing import Any

from scripts.bench.config import EVALS_DIR
from scripts.bench.llm_bench import VOICE_SYSTEM, chat
from scripts.bench.metrics import strip_think
from scripts.bench.tools_eval import load_jsonl

QUALITY_PATH = EVALS_DIR / "quality" / "main_starter.jsonl"
LABELS = ["X", "Y", "Z", *string.ascii_uppercase[:23]]


def run_quality_eval(
    base_url: str, limit: int | None = None, max_tokens: int = 3072
) -> dict[str, Any]:
    prompts = load_jsonl(QUALITY_PATH)[:limit]
    answers: list[dict[str, Any]] = []
    for p in prompts:
        system = VOICE_SYSTEM if p.get("persona") else "You are JARVIS, a capable assistant."
        resp = chat(
            base_url,
            [{"role": "system", "content": system}, {"role": "user", "content": p["prompt"]}],
            max_tokens=max_tokens,
            temperature=0.7,
        )
        choice = resp["choices"][0]
        text = strip_think(choice["message"].get("content") or "")
        timings = resp.get("timings", {})
        answers.append(
            {
                "id": p["id"],
                "answer": text,
                "gen_tps": timings.get("predicted_per_second"),
                "prompt_tps": timings.get("prompt_per_second"),
                # "length" = cut off by max_tokens; the blind review marks it
                "finish_reason": choice.get("finish_reason"),
                "completion_tokens": (resp.get("usage") or {}).get("completion_tokens"),
            }
        )
    return {"answers": answers}


def _shown(answer: dict[str, Any]) -> str:
    """Answer text as the reviewer sees it; a cut-off answer is marked so it isn't judged blind."""
    text = answer["answer"]
    if answer.get("finish_reason") == "length":
        text += "\n\n_(cut off at the output-length limit)_"
    return text


def assign_labels(
    model_ids: list[str], seed: int, labels: list[str] | None = None
) -> dict[str, str]:
    """Random model -> label key (X, Y, Z, ... unless `labels` is given). Raw JSON only."""
    ids = sorted(model_ids)
    random.Random(seed).shuffle(ids)
    pool = labels or LABELS
    return {m: pool[i] for i, m in enumerate(ids)}


def write_blind_review(
    path: Path, per_model: dict[str, dict[str, Any]], key: dict[str, str], seed: int
) -> None:
    """Markdown with answers grouped per prompt, models shown only by label, in shuffled order."""
    prompts = {p["id"]: p for p in load_jsonl(QUALITY_PATH)}
    by_label = {key[m]: {a["id"]: _shown(a) for a in r["answers"]} for m, r in per_model.items()}
    labels = sorted(by_label)
    rng = random.Random(seed + 1)
    lines = [
        f"# Blind review: main-model answers ({path.stem[:10]})",
        "",
        "Rank the models per prompt (best first), then overall. Models appear only as labels; "
        "the key is in the raw bench JSON. Answer order is shuffled per prompt.",
        "",
        f"| Prompt | Ranking (e.g. {' > '.join(labels)}) |",
        "| --- | --- |",
        *[f"| {pid} | |" for pid in prompts if any(pid in by_label[lb] for lb in labels)],
        "| **Overall** | |",
        "",
    ]
    for pid, p in prompts.items():
        present = [lb for lb in labels if pid in by_label[lb]]
        if not present:
            continue
        rng.shuffle(present)
        lines += [f"## {pid} · {p['category']}", "", "> " + p["prompt"].replace("\n", "\n> "), ""]
        for lb in present:
            lines += [f"### Model {lb}", "", by_label[lb][pid] or "_(empty answer)_", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")

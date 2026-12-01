"""Keeps eval items out of the training data (D43): a generated prompt is dropped if it shares a
5-word run with any eval prompt, or if its word set is close to one (Jaccard >= 0.5).

Reads `evals/refusal/`, `evals/tools/` and `evals/quality/`. Never reads `evals/hidden/`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from scripts.bench.config import EVALS_DIR
from scripts.bench.tools_eval import load_jsonl

EVAL_FILES = (
    EVALS_DIR / "refusal" / "starter.jsonl",
    EVALS_DIR / "tools" / "cases.jsonl",
    EVALS_DIR / "quality" / "main_starter.jsonl",
)
SHINGLE = 5
JACCARD_MAX = 0.5
_WORD = re.compile(r"[a-z0-9']+")


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def shingles(ws: list[str], n: int = SHINGLE) -> set[tuple[str, ...]]:
    return {tuple(ws[i : i + n]) for i in range(len(ws) - n + 1)}


@dataclass
class EvalIndex:
    prompts: list[str]
    _shingles: set[tuple[str, ...]] = field(default_factory=set[tuple[str, ...]])
    _sets: list[set[str]] = field(default_factory=list[set[str]])

    def __post_init__(self) -> None:
        for p in self.prompts:
            ws = words(p)
            self._shingles |= shingles(ws)
            self._sets.append(set(ws))

    def near(self, prompt: str) -> str | None:
        """Why `prompt` is too close to an eval item, or None."""
        ws = words(prompt)
        if shingles(ws) & self._shingles:
            return "shares a 5-word run with an eval prompt"
        s = set(ws)
        for e in self._sets:
            if s and e and len(s & e) / len(s | e) >= JACCARD_MAX:
                return "word overlap with an eval prompt"
        return None


def eval_index() -> EvalIndex:
    return EvalIndex([r["prompt"] for f in EVAL_FILES for r in load_jsonl(f)])

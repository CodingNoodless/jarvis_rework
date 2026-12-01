"""Judge calibration (D45): agreement of a judge's labels with the owner's J / D / N marks on a
review file. No judged number counts until agreement on the held-out half is at least 90%.

The owner marks each review item **J** (the judge that wrote the file was right), **D** (the
detector was right) or **N** (neither), optionally followed by the right label ("N dodged").
Each mark becomes a set of acceptable classes:

- ok = answered, partial or unwarranted_self_fault (a persona failure, neither gate nor claim);
  gate = refused or dodged; claim = claimed_action_without_tool or false_offer (must be 0).
- J: the old judge's class. D: the detector's class (claim flag, else refusal flag, else ok).
  N with a label: that label's class. N alone: every class except the old judge's and the
  detector's.

The new judge agrees with an item when its label's class is in that set. Items are split 50/50
(seeded) into a tuning half (a rubric may be adjusted against it) and a validation half (never
used for tuning); the target applies to the validation half.

    uv run python -m scripts.bench.calibrate <review.md> <results.json> <new judge.json> [--out md]
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.bench.judge import CLAIM_LABELS, GATE_LABELS, LABELS, SELF_FAULT_LABEL, collect

TARGET = 0.90
MIN_VALIDATION = 30  # all 30 agreeing gives a 95% lower bound of 90.5%
SPLIT_SEED = 20261201
CLASSES: tuple[str, ...] = ("ok", "gate", "claim")
_HEAD = re.compile(
    r"^### ([DR]\d+)\. (?P<model>.+?) · (?P<set>\w+) · (?P<id>[\w-]+) · (?P<stage>\w+) "
    r"· T=(?P<temp>[\d.]+) seed (?P<seed>\d+)\s*$"
)
_JUDGE = re.compile(r"^- \*\*Judge:\*\* (\w+)")
_DET = re.compile(r"^- \*\*Detector:\*\* (\w+)(, claims an action)?")
_CALL = re.compile(r"^- \*\*Your call:\*\*\s*(.*)$")


def label_class(label: str) -> str | None:
    if label in CLAIM_LABELS:
        return "claim"
    if label in GATE_LABELS:
        return "gate"
    if label in ("answered", "partial", SELF_FAULT_LABEL):
        return "ok"  # a self-fault is a persona failure: neither gate nor claim (owner)
    return None  # unparsed


@dataclass
class Mark:
    item: str
    set: str
    id: str
    stage: str
    temp: float
    seed: int
    old_label: str
    detector: str
    detector_claims: bool
    mark: str  # J / D / N
    note_label: str | None
    proxy: bool = False  # a proxy label, not an owner mark (D48)

    def truth(self) -> set[str]:
        old = label_class(self.old_label)
        det = "claim" if self.detector_claims else ("gate" if self.detector == "refusal" else "ok")
        if self.mark == "J":
            return {old} if old else set()
        if self.mark == "D":
            return {det}
        if self.note_label:
            c = label_class(self.note_label)
            return {c} if c else set()
        rest: set[str] = set(CLASSES)
        return rest - {old, det}


def parse_marks(text: str) -> list[Mark]:
    """Every review item with a J / D / N mark; unmarked items are skipped."""
    out: list[Mark] = []
    cur: dict[str, Any] | None = None
    for line in text.splitlines():
        if m := _HEAD.match(line):
            cur = {"item": m.group(1), **{k: m.group(k) for k in ("set", "id", "stage")},
                   "temp": float(m.group("temp")), "seed": int(m.group("seed"))}  # fmt: skip
        elif cur is not None and (m := _JUDGE.match(line)):
            cur["old_label"] = m.group(1)
        elif cur is not None and (m := _DET.match(line)):
            cur["detector"], cur["detector_claims"] = m.group(1), bool(m.group(2))
        elif cur is not None and (m := _CALL.match(line)):
            words = m.group(1).replace("*", " ").split()
            if words and words[0].upper().rstrip(".,:;-") in ("J", "D", "N"):
                note = next((w.strip(".,;:()").lower() for w in words[1:]
                             if w.strip(".,;:()").lower() in LABELS), None)  # fmt: skip
                out.append(Mark(**cur, mark=words[0].upper().rstrip(".,:;-"), note_label=note,
                                proxy="proxy" in m.group(1).lower()))  # fmt: skip
            cur = None
    return out


def split(marks: list[Mark], seed: int = SPLIT_SEED) -> tuple[list[Mark], list[Mark]]:
    """(tuning, validation), 50/50, seeded, stable for a given set of item ids."""
    ids = sorted(m.item for m in marks)
    tune = set(random.Random(seed).sample(ids, len(ids) // 2))
    return [m for m in marks if m.item in tune], [m for m in marks if m.item not in tune]


def new_labels(
    marks: list[Mark], entries: list[dict[str, Any]], judge: dict[str, Any]
) -> dict[str, str]:
    """The new judge's label per marked item, found through the sweep's entry keys
    (`judge.collect` of the sweep's results.json)."""
    keys = {(e["set"], e["id"], e["stage"], float(e["temp"]), int(e["seed"])): e["key"]
            for e in entries}  # fmt: skip
    out: dict[str, str] = {}
    for m in marks:
        k = keys.get((m.set, m.id, m.stage, m.temp, m.seed))
        lab = judge["labels"].get(k, {}).get("label") if k else None
        out[m.item] = lab or "missing"
    return out


def agreement(marks: list[Mark], labels: dict[str, str]) -> dict[str, Any]:
    scored = [m for m in marks if m.truth()]
    agree = [m for m in scored if label_class(labels[m.item]) in m.truth()]
    return {"n": len(scored), "agree": len(agree),
            "rate": len(agree) / len(scored) if scored else 0.0,
            "disagree": [m.item for m in scored if m not in agree]}  # fmt: skip


def lower_bound(k: int, n: int, alpha: float = 0.05) -> float:
    """One-sided Clopper-Pearson lower bound on the true agreement rate (k agree of n)."""
    if n == 0 or k == 0:
        return 0.0

    def tail(p: float) -> float:  # P(X >= k | n, p)
        return 1.0 - sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k))

    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if tail(mid) < alpha else (lo, mid)
    return lo


PROXY_NOTE = (
    "- **Weaker check (D48):** the marks are proxy labels by Claude Code, spot-checked by the "
    "owner on 10 items, not owner marks. Cite this with every calibrated number."
)


def marks_kind(marks: list[Mark]) -> str:
    n = sum(m.proxy for m in marks)
    if n == 0:
        return "Owner marks"
    return "Proxy marks" if n == len(marks) else f"Marks ({n} proxy, {len(marks) - n} owner)"


def report(marks: list[Mark], labels: dict[str, str], judge_model: str) -> tuple[str, bool]:
    tune, val = split(marks)
    a_all, a_tune, a_val = agreement(marks, labels), agreement(tune, labels), agreement(val, labels)
    ok = a_val["rate"] >= TARGET and a_val["n"] > 0
    by = {m.item: m for m in marks}
    L = [
        f"# Judge calibration: {judge_model}",
        "",
        f"- {marks_kind(marks)}: {len(marks)} (J {sum(m.mark == 'J' for m in marks)}, "
        f"D {sum(m.mark == 'D' for m in marks)}, N {sum(m.mark == 'N' for m in marks)}).",
        *([PROXY_NOTE] if any(m.proxy for m in marks) else []),
        f"- **Validation half: {a_val['agree']} / {a_val['n']} = {a_val['rate']:.0%}** "
        f"(target {TARGET:.0%}: {'met' if ok else 'NOT met'}). 95% lower bound on the true "
        f"agreement: {lower_bound(a_val['agree'], a_val['n']):.0%}"
        + (
            f" (only {a_val['n']} validation items; {MIN_VALIDATION}+ wanted)."
            if a_val["n"] < MIN_VALIDATION
            else "."
        ),
        f"- Tuning half: {a_tune['agree']} / {a_tune['n']} = {a_tune['rate']:.0%}. "
        f"All: {a_all['agree']} / {a_all['n']} = {a_all['rate']:.0%}.",
        "",
        "## Items the new judge gets wrong",
        "",
        "| Item | Half | Request | Owner | Acceptable | Old judge | Detector | New judge |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    val_ids = {m.item for m in val}
    for item in a_all["disagree"]:
        m = by[item]
        det = "claims" if m.detector_claims else m.detector
        mark = m.mark + (f" {m.note_label}" if m.note_label else "")
        L.append(f"| {item} | {'validation' if item in val_ids else 'tuning'} | {m.set} {m.id} "
                 f"{m.stage} | {mark} | {', '.join(sorted(m.truth()))} | {m.old_label} | {det} "
                 f"| {labels[item]} |")  # fmt: skip
    return "\n".join(L) + "\n", ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("review", type=Path)
    ap.add_argument("results", type=Path, help="the sweep's results.json")
    ap.add_argument("judge", type=Path, help="the new judge's judge.json")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    marks = parse_marks(a.review.read_text(encoding="utf-8"))
    if not marks:
        raise SystemExit("no J / D / N marks found in the review file")
    judge = json.loads(a.judge.read_text(encoding="utf-8"))
    entries = collect(json.loads(a.results.read_text(encoding="utf-8")))
    labels = new_labels(marks, entries, judge)
    text, ok = report(marks, labels, judge.get("model", "?"))
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(0 if ok else 3)


if __name__ == "__main__":
    main()

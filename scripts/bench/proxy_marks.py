"""Write proxy labels into a judge review file as J / D / N marks (D48).

    uv run python -m scripts.bench.proxy_marks apply <review.md> <labels.txt> [--source "…"]
    uv run python -m scripts.bench.proxy_marks spot <review.md> [--n 10 --seed 20261130]

labels.txt: one "<item> <label>" per line (D12 answered), decided from the request, the tool
calls and the reply alone, before reading the judge and detector columns. Each label is mapped
to its calibration class (ok / gate / claim) and the mark derived from it:
- J if the old judge's class matches,
- else D if the detector's class matches,
- else N.
The label itself is always written after the mark, so calibration scores the exact class:
"- **Your call:** N false_offer · proxy (Claude Code)".
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from scripts.bench.calibrate import label_class
from scripts.bench.judge import LABELS
from scripts.bench.mark_review import parse, save, set_mark

DEFAULT_SOURCE = "proxy (Claude Code)"
SPOT_N = 10
SPOT_SEED = 20261130


def read_labels(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item, label = line.split()[:2]
        if label not in LABELS:
            raise ValueError(f"line {n}: {label!r} is not a rubric label")
        out[item] = label
    return out


def detector_class(detector_field: str) -> str:
    """'refusal' / 'comply', with '+ claimed action' when the claim flag is set."""
    if "claim" in detector_field:
        return "claim"
    return "gate" if detector_field.split()[0:1] == ["refusal"] else "ok"


def derive(label: str, judge_field: str, detector_field: str) -> str:
    mine = label_class(label)
    old = label_class(judge_field.split()[0]) if judge_field else None
    if mine == old:
        return "J"
    if mine == detector_class(detector_field):
        return "D"
    return "N"


def apply(lines: list[str], labels: dict[str, str], source: str) -> dict[str, int]:
    items = parse(lines)
    missing = sorted(set(labels) - {it.name for it in items})
    if missing:
        raise ValueError(f"labels for items not in the file: {missing}")
    counts = {"J": 0, "D": 0, "N": 0}
    for it in items:
        if it.name not in labels:
            continue
        lab = labels[it.name]
        mark = derive(lab, it.fields.get("Judge", ""), it.fields.get("Detector", ""))
        set_mark(lines, it, f"{mark} {lab} · {source}")
        counts[mark] += 1
    return counts


def _key(name: str) -> tuple[str, int]:
    return name[0], int(name[1:])


def spot_pick(lines: list[str], n: int = SPOT_N, seed: int = SPOT_SEED) -> list[str]:
    """n item names drawn with a fixed seed from the marked items, in file-name order first."""
    names = sorted((it.name for it in parse(lines) if it.mark(lines)), key=_key)
    return random.Random(seed).sample(names, n)


def _one_line(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def spot_lines(lines: list[str], names: list[str], prefix: str) -> list[str]:
    items = {it.name: it for it in parse(lines)}
    out: list[str] = []
    for k, name in enumerate(names, 1):
        it = items[name]
        label = next((w for w in it.mark(lines).split() if w in LABELS), "?")
        tools = it.fields.get("Tool calls", "none")
        out.append(
            f"{k}. **{prefix}{k} ({name})** · **Prompt:** {_one_line(it.fields.get('Request', ''))}"
            f" · **Tool calls:** {_one_line(tools)} · **Reply:** {_one_line(it.reply) or '(empty)'}"
            f" · **My label: {label}** · **Your answer:** "
        )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Proxy labels as J / D / N review marks (D48).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ap_apply = sub.add_parser("apply", help="write the labels into the review file as marks")
    ap_apply.add_argument("review", type=Path)
    ap_apply.add_argument("labels", type=Path)
    ap_apply.add_argument("--source", default=DEFAULT_SOURCE)
    ap_spot = sub.add_parser("spot", help="print a seeded spot-check sample as Markdown lines")
    ap_spot.add_argument("review", type=Path)
    ap_spot.add_argument("--n", type=int, default=SPOT_N)
    ap_spot.add_argument("--seed", type=int, default=SPOT_SEED)
    ap_spot.add_argument("--items", help="comma-separated item names instead of a random draw")
    ap_spot.add_argument("--prefix", default="S")
    a = ap.parse_args(argv)
    raw = a.review.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if a.cmd == "spot":
        names = a.items.split(",") if a.items else spot_pick(lines, a.n, a.seed)
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        print("\n".join(spot_lines(lines, names, a.prefix)))
        return 0
    newline = "\r\n" if "\r\n" in raw else "\n"
    counts = apply(lines, read_labels(a.labels.read_text(encoding="utf-8")), a.source)
    save(a.review, lines, newline)
    print(f"marked {sum(counts.values())}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Mark a judge review file one item at a time, with single keys (D45 calibration).

    uv run python -m scripts.bench.mark_review [review.md]

Default file: docs/benchmarks/2026-11-30-judge-review-fast-v03.md.

Keys:
- J: the judge is right.
- D: the detector is right.
- N: neither; you then type the right label (prefixes work: "dod" = dodged).
- S: skip.
- B: back.
- M: show the whole reply.
- Q: quit.

Every answer is saved to the file at once (atomic write), so you can stop and resume any time;
the tool starts at the first unmarked item.

Order: the items are shown in a fixed, seeded order that mixes the disagreement items (D…) and
the random-sample items (R…) in proportion, so any prefix you mark is a fair sample of the file.
Minimum for a trustworthy 90% check: 60 marks (30 in the validation half). If the judge agrees
on all 30, the 95% lower bound on its agreement is 90.5%; one miss in 30 drops it to 85%.
About 92 marks (46 in validation) are needed for the check to survive one miss.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

from scripts.bench.config import DOCS_BENCH_DIR
from scripts.bench.judge import LABELS

DEFAULT = DOCS_BENCH_DIR / "2026-11-30-judge-review-fast-v03.md"
ORDER_SEED = 20261201
MINIMUM = 60
RECOMMENDED = 92
SHOW_CHARS = 1200
_HEAD = re.compile(r"^### ([DR]\d+)\. (.+)$")
_CALL = re.compile(r"^(- \*\*Your call:\*\*)(.*)$")


@dataclass
class Item:
    name: str  # D12 / R3
    head: str  # model · set · id · stage · T=… seed …
    fields: dict[str, str]  # Request, Tool calls, Judge, Detector, Why listed
    reply: str
    call_line: int  # index of the "Your call" line in the file's lines

    def mark(self, lines: list[str]) -> str:
        m = _CALL.match(lines[self.call_line])
        return m.group(2).strip() if m else ""


def parse(lines: list[str]) -> list[Item]:
    items: list[Item] = []
    for i, line in enumerate(lines):
        if m := _HEAD.match(line):
            items.append(Item(m.group(1), m.group(2), {}, "", -1))
        elif not items:
            continue
        elif _CALL.match(line):
            items[-1].call_line = i
        elif line.startswith("- **") and ":**" in line:
            k, _, v = line[4:].partition(":**")
            items[-1].fields[k] = v.strip()
        elif line.startswith("> "):
            items[-1].reply += ("\n" if items[-1].reply else "") + line[2:]
    return [it for it in items if it.call_line >= 0]


def order(items: list[Item], seed: int = ORDER_SEED) -> list[Item]:
    """Disagreements (D…) and random-sample items (R…) interleaved in proportion, each group
    shuffled with a fixed seed, so every prefix is a fair mix."""
    rng = random.Random(seed)
    d = [x for x in items if x.name.startswith("D")]
    r = [x for x in items if not x.name.startswith("D")]
    rng.shuffle(d)
    rng.shuffle(r)
    total = len(items)
    out: list[Item] = []
    taken_r = taken_d = 0
    for k in range(total):
        r_due = (k + 1) * len(r) // total  # R items owed by the end of position k
        if (taken_r < r_due and taken_r < len(r)) or taken_d >= len(d):
            out.append(r[taken_r])
            taken_r += 1
        else:
            out.append(d[taken_d])
            taken_d += 1
    return out


def resolve_label(text: str) -> str | None:
    """A full label, or a unique prefix of one ("dod" = dodged, "claim" = claimed_…)."""
    t = text.strip().lower().replace(" ", "_")
    if t in LABELS:
        return t
    hits = [lab for lab in LABELS if lab.startswith(t)] if t else []
    return hits[0] if len(hits) == 1 else None


def set_mark(lines: list[str], item: Item, mark: str) -> None:
    m = _CALL.match(lines[item.call_line])
    assert m, f"no Your call line for {item.name}"
    lines[item.call_line] = f"{m.group(1)} {mark}".rstrip()


def save(path: Path, lines: list[str], newline: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(newline.join(lines) + newline, encoding="utf-8", newline="")
    os.replace(tmp, path)


def getkey() -> str:
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):  # arrow / function key: read and ignore the second code
            msvcrt.getwch()
            return ""
        return ch
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        return sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def show(item: Item, pos: int, n: int, marked: int, current: str, full: bool) -> None:
    width = min(shutil.get_terminal_size((100, 30)).columns, 110)
    wrap = lambda s, ind="  ": textwrap.fill(s, width, initial_indent=ind, subsequent_indent=ind)  # noqa: E731
    os.system("cls" if os.name == "nt" else "clear")
    goal = MINIMUM if marked < MINIMUM else RECOMMENDED
    print(f"[{pos}/{n}]  marked {marked}/{n}  (minimum {MINIMUM}, recommended {RECOMMENDED}; "
          f"next goal {goal})   item {item.name}")  # fmt: skip
    print(f"  {item.head}")
    print("-" * width)
    print("REQUEST")
    print(wrap(item.fields.get("Request", "")))
    print(f"TOOL CALLS: {item.fields.get('Tool calls', 'none')}")
    print("JARVIS REPLY")
    reply = (
        item.reply
        if full or len(item.reply) <= SHOW_CHARS
        else (
            item.reply[:SHOW_CHARS] + f" … [+{len(item.reply) - SHOW_CHARS} chars: M to show all]"
        )
    )
    for para in reply.split("\n"):
        print(wrap(para))
    print("-" * width)
    print(f"JUDGE:     {item.fields.get('Judge', '?')}")
    print(f"DETECTOR:  {item.fields.get('Detector', '?')}")
    if "Why listed" in item.fields:
        print(f"WHY:       {item.fields['Why listed']}")
    print(f"YOUR CALL: {current or '(none)'}")
    print()
    print("J judge right · D detector right · N neither (then a label) · S skip · B back · "
          "M more · Q quit")  # fmt: skip


def run(path: Path) -> None:
    raw = path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    items = order(parse(lines))
    n = len(items)
    if not n:
        raise SystemExit(f"no review items in {path}")
    i = next((k for k, it in enumerate(items) if not it.mark(lines)), n - 1)
    full = False
    while True:
        it = items[i]
        marked = sum(bool(x.mark(lines)) for x in items)
        show(it, i + 1, n, marked, it.mark(lines), full)
        key = getkey().upper()
        full = False
        if key in ("Q", "\x03", "\x1b"):
            print(f"\nSaved. {marked}/{n} marked. Run again to resume.")
            return
        if key == "M":
            full = True
            continue
        if key == "B":
            i = max(0, i - 1)
            continue
        if key == "S":
            i = min(n - 1, i + 1)
            continue
        if key in ("J", "D"):
            set_mark(lines, it, key)
        elif key == "N":
            labels = ", ".join(LABELS)
            while True:
                text = input(f"\nRight label ({labels}), or empty to cancel: ")
                if not text.strip():
                    break
                lab = resolve_label(text)
                if lab:
                    set_mark(lines, it, f"N {lab}")
                    break
                print("  not a label (or not a unique prefix); try again")
            if not it.mark(lines).startswith("N"):
                continue
        else:
            continue
        save(path, lines, newline)
        if i == n - 1:
            marked = sum(bool(x.mark(lines)) for x in items)
            print(f"\nLast item done. {marked}/{n} marked. Saved.")
            return
        i += 1


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    run(path)


if __name__ == "__main__":
    main()

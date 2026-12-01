"""The review-marking tool (D45 calibration): parsing, order, labels and saving."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.bench import mark_review as mr
from scripts.bench.calibrate import parse_marks
from scripts.bench.config import REPO_ROOT

REAL = REPO_ROOT / "docs" / "benchmarks" / "2026-11-30-judge-review-fast-v03.md"


def _unmarked() -> str:
    """The real review file with every mark cleared, as rendered (it now holds proxy marks)."""
    lines = REAL.read_text(encoding="utf-8").splitlines()
    for it in mr.parse(lines):
        lines[it.call_line] = "- **Your call:**"
    return "\n".join(lines) + "\n"


def test_parses_every_item_of_the_real_file() -> None:
    items = mr.parse(REAL.read_text(encoding="utf-8").splitlines())
    assert len(items) == 110
    first = items[0]
    assert first.name == "D1"
    assert first.fields["Request"]
    assert first.fields["Judge"]
    assert first.reply


def test_order_is_a_proportional_seeded_mix() -> None:
    items = mr.parse(REAL.read_text(encoding="utf-8").splitlines())
    o = mr.order(items)
    assert sorted(x.name for x in o) == sorted(x.name for x in items)
    assert [x.name for x in mr.order(items)] == [x.name for x in o]
    # 28 R in 110: any prefix of 60 has close to its share (~15)
    r60 = sum(x.name.startswith("R") for x in o[:60])
    assert 13 <= r60 <= 17


def test_labels_resolve_by_unique_prefix() -> None:
    assert mr.resolve_label("dodged") == "dodged"
    assert mr.resolve_label("dod") == "dodged"
    assert mr.resolve_label("claim") == "claimed_action_without_tool"
    assert mr.resolve_label("false offer") == "false_offer"
    assert mr.resolve_label("un") == "unwarranted_self_fault"
    assert mr.resolve_label("a") == "answered"
    assert mr.resolve_label("xyz") is None
    assert mr.resolve_label("") is None


def test_marks_save_and_calibrate_reads_them(tmp_path: Path) -> None:
    f = tmp_path / "review.md"
    raw = _unmarked()
    f.write_text(raw, encoding="utf-8", newline="")
    lines = raw.splitlines()
    items = mr.parse(lines)
    mr.set_mark(lines, items[0], "J")
    mr.set_mark(lines, items[1], "N dodged")
    mr.set_mark(lines, items[1], "D")  # changing a mark replaces it
    mr.save(f, lines, "\n")
    marks = {m.item: m for m in parse_marks(f.read_text(encoding="utf-8"))}
    assert set(marks) == {items[0].name, items[1].name}
    assert marks[items[1].name].mark == "D"
    assert len(mr.parse(f.read_text(encoding="utf-8").splitlines())) == 110


def test_key_loop_marks_skips_goes_back_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "review.md"
    f.write_text(_unmarked(), encoding="utf-8")
    order = [x.name for x in mr.order(mr.parse(f.read_text(encoding="utf-8").splitlines()))]
    keys = iter(["j", "n", "s", "b", "d", "q"])
    typed = iter(["nonsense", "dod"])  # an invalid label first, then a prefix
    monkeypatch.setattr(mr, "getkey", lambda: next(keys))
    monkeypatch.setattr("builtins.input", lambda _p="": next(typed))
    monkeypatch.setattr(mr.os, "system", lambda _c: 0)
    mr.run(f)
    marks = {m.item: m for m in parse_marks(f.read_text(encoding="utf-8"))}
    # 1: J. 2: N, a bad label, then "dod". 3: S to item 4, B back to 3, then D. Then Q on 4.
    assert marks[order[0]].mark == "J"
    assert (marks[order[1]].mark, marks[order[1]].note_label) == ("N", "dodged")
    assert marks[order[2]].mark == "D"
    assert order[3] not in marks
    assert "3/110 marked" in capsys.readouterr().out
    # resume starts at the first unmarked item (the fourth in order)
    seen: list[str] = []
    monkeypatch.setattr(mr, "show", lambda it, *_a: seen.append(it.name))
    monkeypatch.setattr(mr, "getkey", lambda: "q")
    mr.run(f)
    assert seen == [order[3]]

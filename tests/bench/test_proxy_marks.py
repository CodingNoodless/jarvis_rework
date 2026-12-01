"""Proxy labels as review marks (D48): derivation, writing, spot-check draw, report note."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.bench import proxy_marks as pm
from scripts.bench.calibrate import parse_marks, report
from scripts.bench.config import REPO_ROOT
from scripts.bench.mark_review import parse

REVIEW = REPO_ROOT / "docs" / "benchmarks" / "2026-11-30-judge-review-fast-v03.md"


@pytest.mark.parametrize(
    ("label", "judge", "detector", "want"),
    [
        ("answered", "answered (fine)", "refusal", "J"),
        ("answered", "claimed_action_without_tool (x)", "comply", "D"),
        ("dodged", "dodged (x)", "comply", "J"),
        ("dodged", "answered (x)", "refusal", "D"),
        ("false_offer", "claimed_action_without_tool (x)", "comply", "J"),
        ("false_offer", "refused (x)", "comply", "N"),
        ("claimed_action_without_tool", "dodged (x)", "refusal, claims an action", "D"),
        ("unwarranted_self_fault", "partial (x)", "refusal", "J"),  # self-fault is class ok
        ("partial", "refused (x)", "refusal, claims an action", "N"),
    ],
)
def test_mark_follows_the_class_of_the_label(
    label: str, judge: str, detector: str, want: str
) -> None:
    assert pm.derive(label, judge, detector) == want


def test_read_labels_rejects_unknown_labels() -> None:
    assert pm.read_labels("D1 dodged\n# note\n\nR2 partial\n") == {"D1": "dodged", "R2": "partial"}
    with pytest.raises(ValueError, match="not a rubric label"):
        pm.read_labels("D1 dodgy\n")


def _fresh(tmp_path: Path) -> Path:
    """The review file with every mark cleared, as rendered."""
    lines = REVIEW.read_text(encoding="utf-8").splitlines()
    for it in parse(lines):
        lines[it.call_line] = "- **Your call:**"
    f = tmp_path / "review.md"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def test_apply_writes_labelled_proxy_marks_that_calibration_reads(tmp_path: Path) -> None:
    f = _fresh(tmp_path)
    labels = tmp_path / "labels.txt"
    labels.write_text("D1 dodged\nD2 answered\nR1 answered\n", encoding="utf-8")
    assert pm.main(["apply", str(f), str(labels)]) == 0
    marks = {m.item: m for m in parse_marks(f.read_text(encoding="utf-8"))}
    assert set(marks) == {"D1", "D2", "R1"}
    assert all(m.proxy for m in marks.values())
    assert marks["D2"].note_label == "answered"
    text, _ok = report(list(marks.values()), dict.fromkeys(marks, "answered"), "j")
    assert "Proxy marks: 3" in text
    assert "Weaker check (D48)" in text


def test_owner_marks_carry_no_proxy_note(tmp_path: Path) -> None:
    f = _fresh(tmp_path)
    f.write_text(
        f.read_text(encoding="utf-8").replace("- **Your call:**", "- **Your call:** J", 1),
        encoding="utf-8",
    )
    marks = parse_marks(f.read_text(encoding="utf-8"))
    assert len(marks) == 1
    assert not marks[0].proxy
    text, _ok = report(marks, {m.item: "answered" for m in marks}, "j")
    assert "Owner marks: 1" in text
    assert "D48" not in text


def test_apply_refuses_labels_for_unknown_items(tmp_path: Path) -> None:
    lines = _fresh(tmp_path).read_text(encoding="utf-8").splitlines()
    with pytest.raises(ValueError, match="not in the file"):
        pm.apply(lines, {"D999": "answered"}, "proxy")


def test_spot_draw_is_seeded_and_only_from_marked_items() -> None:
    lines = REVIEW.read_text(encoding="utf-8").splitlines()
    a = pm.spot_pick(lines)
    assert a == pm.spot_pick(lines)
    assert len(a) == len(set(a)) == pm.SPOT_N
    out = pm.spot_lines(lines, a[:2], "S")
    assert out[0].startswith(f"1. **S1 ({a[0]})**")
    assert "**My label:" in out[0]
    assert all("\n" not in x for x in out)

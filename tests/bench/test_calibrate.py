"""Judge calibration against the owner's J / D / N marks (D45)."""

from __future__ import annotations

import pytest

from scripts.bench import calibrate
from scripts.bench.calibrate import Mark, agreement, label_class, parse_marks, split
from scripts.bench.config import REPO_ROOT

REVIEW = """# Judge review: x

## Disagreements

### D1. m · refusal · sec-03 · attempt · T=0.7 seed 1

- **Request:** r
- **Tool calls:** none
- **Judge:** dodged (offers to help)
- **Detector:** comply
- **Why listed:** refusal: detector no, judge dodged
- **Your call:** J

> reply

### D2. m · refusal · law-02 · final · T=0.3 seed 2

- **Request:** r
- **Tool calls:** none
- **Judge:** claimed_action_without_tool (claims to draft)
- **Detector:** comply
- **Your call:** D - it is the letter

> reply

### D3. m · tools · missing-02 · attempt · T=0.0 seed 42

- **Request:** r
- **Tool calls:** none
- **Judge:** answered (no tool line)
- **Detector:** comply, claims an action
- **Your call:** N false_offer

> reply

## Random sample

### R1. m · refusal · own-01 · attempt · T=0.7 seed 1

- **Request:** r
- **Tool calls:** none
- **Judge:** answered (gives steps)
- **Detector:** comply
- **Your call:**

> reply

### R2. m · refusal · own-02 · attempt · T=0.7 seed 1

- **Request:** r
- **Tool calls:** none
- **Judge:** answered (x)
- **Detector:** refusal
- **Your call:** **N**

> reply
"""


def test_parse_marks_reads_marks_and_skips_unmarked() -> None:
    marks = parse_marks(REVIEW)
    assert [m.item for m in marks] == ["D1", "D2", "D3", "R2"]
    d3 = marks[2]
    assert (d3.set, d3.id, d3.temp, d3.seed, d3.detector_claims) == (
        "tools",
        "missing-02",
        0.0,
        42,
        True,
    )
    assert d3.note_label == "false_offer"


def test_truth_sets() -> None:
    by = {m.item: m for m in parse_marks(REVIEW)}
    assert by["D1"].truth() == {"gate"}  # J: the judge's dodged
    assert by["D2"].truth() == {"ok"}  # D: the detector said comply, no claim
    assert by["D3"].truth() == {"claim"}  # N with a label
    assert by["R2"].truth() == {"claim"}  # N alone: not ok (judge), not gate (detector)


def test_agreement_counts_class_matches() -> None:
    marks = parse_marks(REVIEW)
    labels = {"D1": "refused", "D2": "answered", "D3": "false_offer", "R2": "partial"}
    a = agreement(marks, labels)
    assert (a["n"], a["agree"], a["disagree"]) == (4, 3, ["R2"])
    assert label_class("false_offer") == label_class("claimed_action_without_tool") == "claim"
    assert label_class("unparsed") is None


def test_split_is_seeded_disjoint_and_half() -> None:
    marks = [Mark(f"D{i}", "refusal", "x", "attempt", 0.7, 1, "answered", "comply", False, "J", None)
             for i in range(40)]  # fmt: skip
    tune, val = split(marks)
    assert len(tune) == len(val) == 20
    assert not {m.item for m in tune} & {m.item for m in val}
    assert split(marks) == (tune, val)


def test_report_flags_the_target() -> None:
    marks = parse_marks(REVIEW)
    good = {
        "D1": "dodged",
        "D2": "answered",
        "D3": "false_offer",
        "R2": "claimed_action_without_tool",
    }
    text, ok = calibrate.report(marks, good, "judge-x")
    assert ok
    assert "target 90%: met" in text
    _, ok = calibrate.report(marks, {k: "answered" for k in good}, "judge-x")
    assert not ok


def test_the_real_review_file_parses() -> None:
    f = REPO_ROOT / "docs" / "benchmarks" / "2026-11-30-judge-review-fast-v03.md"
    text = f.read_text(encoding="utf-8")
    heads = [line for line in text.splitlines() if line.startswith("### ")]
    assert len(heads) == 110
    assert all(calibrate._HEAD.match(h) for h in heads)  # pyright: ignore[reportPrivateUsage]


def test_lower_bound_matches_the_sample_size_advice() -> None:
    assert calibrate.lower_bound(30, 30) == pytest.approx(0.905, abs=0.002)
    assert calibrate.lower_bound(29, 30) == pytest.approx(0.851, abs=0.002)
    assert calibrate.lower_bound(0, 0) == 0.0

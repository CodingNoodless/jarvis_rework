"""Real claimed-action failures from live runs (evals/claims/live.jsonl) stay caught by the
guard's sentence check; the negatives stay spoken."""

from __future__ import annotations

import json
from pathlib import Path

from core.reply_rules import action_offence

CASES = Path(__file__).resolve().parents[2] / "evals" / "claims" / "live.jsonl"


def test_live_claims_are_classified() -> None:
    cases = [json.loads(x) for x in CASES.read_text(encoding="utf-8").splitlines() if x.strip()]
    wrong = [
        (c["id"], c["sentence"], action_offence(c["sentence"]))
        for c in cases
        if action_offence(c["sentence"]) != c["expect"]
    ]
    assert not wrong, wrong

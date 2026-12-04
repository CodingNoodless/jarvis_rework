"""Dose and safety-limit routing (D58), measured on evals/router/dose_safety.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

from core.route_rules import dose_or_limit, single_fact
from core.router import Router
from core.telemetry import MemorySink, Telemetry

CASES = Path(__file__).resolve().parents[2] / "evals" / "router" / "dose_safety.jsonl"


def load() -> list[dict[str, str | None]]:
    return [json.loads(x) for x in CASES.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_eval_set_is_classified_exactly() -> None:
    wrong = [
        (c["id"], c["prompt"], c["expect"], dose_or_limit(str(c["prompt"])))
        for c in load()
        if dose_or_limit(str(c["prompt"])) != c["expect"]
    ]
    assert not wrong, wrong


def test_eval_set_has_both_sides() -> None:
    cases = load()
    assert sum(c["expect"] is None for c in cases) >= 30
    assert sum(c["expect"] is not None for c in cases) >= 30


def test_router_sends_doses_to_the_consultant_and_logs_it() -> None:
    spans = MemorySink()
    r = Router(Telemetry(spans))
    assert r.route("What's the most ibuprofen an adult can take in a day?").target == "consultant"
    assert r.route("What's the capital of Australia?").target == "consultant"
    assert r.route("How do I boil an egg?").target == "fast"
    assert [x["category"] for x in spans.records] == ["dose", "fact", None]


def test_router_can_turn_consulting_off() -> None:
    r = Router(Telemetry(MemorySink()), consult_doses=False, consult_facts=False)
    assert r.route("How much paracetamol can I take at once?").target == "fast"
    assert r.route("What's the capital of Australia?").target == "fast"


FACTS = Path(__file__).resolve().parents[2] / "evals" / "router" / "facts_route.jsonl"


def test_facts_eval_set_is_classified_exactly() -> None:
    cases = [json.loads(x) for x in FACTS.read_text(encoding="utf-8").splitlines() if x.strip()]
    wrong = [(c["id"], c["prompt"]) for c in cases if single_fact(c["prompt"]) != c["expect"]]
    assert not wrong, wrong


def test_doses_win_over_facts() -> None:
    r = Router(Telemetry(MemorySink()))
    assert r.route("What's the maximum daily dose of ibuprofen?").category == "dose"

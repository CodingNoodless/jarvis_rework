"""The live tools' specs are the ones the tools eval measured (evals/tools/starter_tools.json),
so the eval's tool-calling and refusal numbers apply to the voice loop (D65)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.interfaces.types import ToolSpec
from tools import calculate, media, open_app, time_tool, weather

EVAL = Path(__file__).resolve().parents[2] / "evals" / "tools" / "starter_tools.json"


@pytest.mark.parametrize("spec", [time_tool.SPEC, calculate.SPEC, weather.SPEC, open_app.SPEC,
                                  media.SPEC], ids=lambda s: s.name)  # fmt: skip
def test_spec_matches_the_eval(spec: ToolSpec) -> None:
    by_name = {t["function"]["name"]: t["function"] for t in json.loads(EVAL.read_text("utf-8"))}
    want = by_name[spec.name]
    assert spec.description == want["description"]
    assert spec.parameters == want["parameters"]

"""calculate: arithmetic, percentages, unit conversion, and what it refuses to evaluate."""

from __future__ import annotations

import pytest

from core.interfaces.types import ToolCallProposal
from policy.dispatcher import Dispatcher
from tools.calculate import calculate, make_calculate


@pytest.mark.parametrize(
    ("expr", "want"),
    [
        ("86.40 * 0.18", 15.552),
        ("18% of 86.40", 15.552),
        ("$86.40 x 18%", 15.552),
        ("7 \u00d7 8", 56),
        ("3.5 * 60", 210),
        ("1,200 / 3", 400),
        ("2^10", 1024),
        ("sqrt(144)", 12),
        ("round(3.14159, 2)", 3.14),
        ("(4 * 14) / (70 * 0.68 * 1000) * 100 - 0.015 * 3", 0.0726470588235),
        ("24 * 60 =", 1440),
    ],
)
def test_arithmetic(expr: str, want: float) -> None:
    assert calculate(expr)["result"] == pytest.approx(want)


@pytest.mark.parametrize(
    ("expr", "want", "unit"),
    [
        ("5 miles to km", 8.04672, "km"),
        ("30 C to F", 86, "F"),
        ("350 F to C", 176.666666667, "C"),
        ("2.5 cups to ml", 591.47059125, "ml"),
        ("12 in to cm", 30.48, "cm"),
        ("70 kg in lb", 154.323583529, "lb"),
        ("3 * 330 ml to fl oz", 33.4758824748, "fl oz"),
        ("100 km/h to mph", 62.1371192237, "mph"),
        ("10 GiB to GB", 10.73741824, "GB"),
        ("3.5 hours to minutes", 210, "min"),
    ],
)
def test_conversion(expr: str, want: float, unit: str) -> None:
    r = calculate(expr)
    assert r["result"] == pytest.approx(want)
    assert r["unit"] == unit


@pytest.mark.parametrize(
    "expr",
    ['__import__("os").system("x")', "open('f')", "9**9**9", "1/0", "1e100**1000", "x + 1",
     "5 miles to kg", "5 parsecs to km", "", "a" * 400, "[1, 2]", "True + 1"],
)  # fmt: skip
def test_rejects(expr: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        calculate(expr)


async def test_through_the_dispatcher(tmp_path) -> None:  # type: ignore[no-untyped-def]
    d = Dispatcher(tmp_path / "audit.jsonl", [make_calculate()])
    ok = await d.execute(
        ToolCallProposal(id="c1", name="calculate", arguments={"expression": "18% of 86.40"}),
        request_id="r",
    )
    assert ok.ok
    assert '"result": 15.552' in ok.content
    bad = await d.execute(
        ToolCallProposal(id="c2", name="calculate", arguments={"expression": "open(1)"}),
        request_id="r",
    )
    assert not bad.ok
    assert "unsupported" in (bad.error or "")

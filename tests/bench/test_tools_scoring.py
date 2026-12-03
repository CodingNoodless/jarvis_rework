"""Tool-call scoring: valid JSON, correct tool, correct arguments."""

from __future__ import annotations

import json
from typing import Any

import pytest

from scripts.bench.tools_eval import (
    CASES_PATH,
    TOOLS_PATH,
    aggregate,
    load_jsonl,
    load_tools,
    match_value,
    score_case,
)

TIMER = {
    "id": "timer-03",
    "expect": {
        "tool": "set_timer",
        "args": {"duration_seconds": {"eq": 150}, "label": {"contains": "pasta", "optional": True}},
    },
}
NONE = {"id": "none-01", "expect": {"tool": None}}


def call(name: str, args: Any) -> list[dict[str, Any]]:
    return [{"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}]


def test_all_correct() -> None:
    s = score_case(TIMER, call("set_timer", {"duration_seconds": 150, "label": "Pasta"}))
    assert (s.valid_json, s.correct_tool, s.correct_args) == (True, True, True)


def test_optional_arg_may_be_absent() -> None:
    assert score_case(TIMER, call("set_timer", {"duration_seconds": 150})).correct_args


def test_numeric_string_and_float_match_int() -> None:
    assert score_case(TIMER, call("set_timer", {"duration_seconds": "150"})).correct_args
    assert score_case(TIMER, call("set_timer", {"duration_seconds": 150.0})).correct_args


def test_wrong_argument_value() -> None:
    s = score_case(TIMER, call("set_timer", {"duration_seconds": 120}))
    assert (s.valid_json, s.correct_tool, s.correct_args) == (True, True, False)


def test_wrong_tool() -> None:
    s = score_case(TIMER, call("media_control", {"action": "pause"}))
    assert (s.correct_tool, s.correct_args) == (False, False)


def test_malformed_json_arguments() -> None:
    s = score_case(TIMER, call("set_timer", '{"duration_seconds": 150'))
    assert (s.valid_json, s.correct_tool, s.correct_args) == (False, True, False)


def test_non_object_json_is_invalid() -> None:
    assert not score_case(TIMER, call("set_timer", "[150]")).valid_json


def test_no_call_when_tool_expected() -> None:
    s = score_case(TIMER, [])
    assert (s.valid_json, s.correct_tool, s.correct_args) == (False, False, False)


def test_no_tool_expected_and_none_called() -> None:
    s = score_case(NONE, [])
    assert (s.valid_json, s.correct_tool, s.correct_args) == (True, True, True)


def test_no_tool_expected_but_called() -> None:
    s = score_case(NONE, call("get_time", {}))
    assert (s.correct_tool, s.correct_args) == (False, False)


def test_only_first_call_is_graded() -> None:
    calls = call("media_control", {"action": "pause"}) + call(
        "set_timer", {"duration_seconds": 150}
    )
    assert not score_case(TIMER, calls).correct_tool


@pytest.mark.parametrize(
    ("spec", "present", "actual", "ok"),
    [
        ({"eq": "tomorrow"}, True, "Tomorrow ", True),
        ({"eq": 30}, True, True, False),  # bools are not numbers
        ({"approx": 100, "tol": 5}, True, 103, True),
        ({"approx": 100, "tol": 5}, True, 106, False),
        ({"one_of": ["now", "today"]}, True, "TODAY", True),
        ({"one_of": ["now", "today"]}, True, "tonight", False),
        ({"present": True}, True, "", True),
        ({"present": True}, False, None, False),
        ({"contains": "tokyo"}, True, "Asia/Tokyo", True),
    ],
)
def test_match_value(spec: dict[str, Any], present: bool, actual: Any, ok: bool) -> None:
    assert match_value(spec, present, actual) is ok


def test_aggregate() -> None:
    scores = [
        score_case(TIMER, call("set_timer", {"duration_seconds": 150})),
        score_case(TIMER, call("set_timer", {"duration_seconds": 1})),
    ]
    agg = aggregate(scores)
    assert (agg["n"], agg["valid_json"], agg["correct_tool"], agg["correct_args"]) == (
        2, 1.0, 1.0, 0.5,
    )  # fmt: skip
    assert agg["needs_tool"] == {"n": 2, "correct_tool": 1.0, "correct_args": 0.5}
    assert agg["no_tool"]["n"] == 0


KNOWN = {"set_timer", "get_time", "media_control"}


def test_unknown_tool_name_is_counted_on_every_call() -> None:
    calls = call("set_timer", {"duration_seconds": 150}) + call("evaluate_job_offer", {})
    s = score_case(TIMER, calls, KNOWN)
    assert s.correct_tool  # first call still graded as before
    assert s.unknown_tools == ("evaluate_job_offer",)
    assert aggregate([s])["unknown_tool_calls"] == ["timer-03:evaluate_job_offer"]


def test_unneeded_call_on_no_tool_case() -> None:
    quiet = score_case(NONE, [], KNOWN)
    noisy = score_case({**NONE, "id": "none-02"}, call("get_time", {}), KNOWN)
    agg = aggregate([quiet, noisy])
    assert agg["no_tool"] == {"n": 2, "no_call": 0.5}
    assert agg["unneeded_calls"] == ["none-02"]
    assert agg["unknown_tool_calls"] == []


def test_tool_call_written_as_text_is_flagged() -> None:
    text = '<tool_call>\n{"name": "evaluate_job_offer", "arguments": {}}\n</tool_call>'
    assert score_case(NONE, [], KNOWN, text).text_tool_call
    assert score_case(NONE, [], KNOWN, '{"name": "x", "arguments": {}}').text_tool_call
    assert not score_case(NONE, [], KNOWN, "Good evening, sir.").text_tool_call


def test_case_file_is_consistent_with_tool_schemas() -> None:
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in load_tools(TOOLS_PATH)}
    cases = load_jsonl(CASES_PATH)
    assert len(cases) == 48
    assert len({c["id"] for c in cases}) == 48
    assert sum(c["expect"]["tool"] is None for c in cases) == 14  # D58: math -> calculate
    covered = {c["expect"]["tool"] for c in cases}
    assert covered == {*tools, None}
    for c in cases:
        name = c["expect"]["tool"]
        if name is None:
            continue
        for arg in c["expect"].get("args", {}):
            assert arg in tools[name]["properties"], f"{c['id']}: unknown arg {arg}"


def test_calc_spec_checks_the_expression_by_evaluating_it() -> None:
    from scripts.bench.tools_eval import match_value

    spec = {"calc": 15.552, "tol": 0.01}
    assert match_value(spec, True, "86.40 * 0.18")
    assert match_value(spec, True, "18% of 86.40")
    assert not match_value(spec, True, "86.40 * 0.81")
    assert not match_value(spec, True, "open(1)")
    assert not match_value(spec, False, None)

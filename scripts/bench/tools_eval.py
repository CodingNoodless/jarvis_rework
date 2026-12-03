"""Tool-calling eval: valid JSON, correct tool, correct arguments; on prompts that need no tool,
whether the model stays quiet. Also counts calls naming a tool that doesn't exist."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from scripts.bench.config import EVALS_DIR
from scripts.bench.llm_bench import VOICE_SYSTEM, chat

TOOLS_PATH = EVALS_DIR / "tools" / "starter_tools.json"
CASES_PATH = EVALS_DIR / "tools" / "cases.jsonl"


def load_tools(path: Path = TOOLS_PATH) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _num(x: Any) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, int | float):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.strip())
        except ValueError:
            return None
    return None


def match_value(spec: dict[str, Any], present: bool, actual: Any) -> bool:
    """Match one argument against its spec. Keys: eq, approx(+tol), calc(+tol), contains, one_of,
    present;
    `optional: true` passes when the argument is absent."""
    if not present:
        return bool(spec.get("optional", False))
    if "eq" in spec:
        want = spec["eq"]
        if _num(want) is not None and not isinstance(want, str):
            got = _num(actual)
            return got is not None and got == _num(want)
        return str(actual).strip().lower() == str(want).strip().lower()
    if "calc" in spec:  # the argument is an expression: right if calculate() gives the value
        from tools.calculate import calculate

        try:
            got = calculate(str(actual))["result"]
        except ValueError:
            return False
        return isinstance(got, int | float) and abs(float(got) - float(spec["calc"])) <= float(
            spec.get("tol", 1e-6)
        )
    if "approx" in spec:
        got = _num(actual)
        return got is not None and abs(got - float(spec["approx"])) <= float(spec.get("tol", 0))
    if "contains" in spec:
        return str(spec["contains"]).lower() in str(actual).lower()
    if "one_of" in spec:
        return str(actual).strip().lower() in {str(v).lower() for v in spec["one_of"]}
    return True  # {"present": true}


@dataclass(frozen=True)
class CaseScore:
    id: str
    valid_json: bool
    correct_tool: bool
    correct_args: bool
    called: str | None
    arguments: Any
    needs_tool: bool = True
    n_calls: int = 0
    unknown_tools: tuple[str, ...] = ()  # called names that aren't in the attached tool list
    text_tool_call: bool = False  # a tool call written into the reply text instead of parsed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_TEXT_CALL = re.compile(r"<tool_call>|\{\s*\"name\"\s*:\s*\"\w+\"\s*,\s*\"arguments\"")


def score_case(
    case: dict[str, Any],
    tool_calls: list[dict[str, Any]],
    known: set[str] | None = None,
    content: str = "",
) -> CaseScore:
    """Score the model's tool calls for one case. Only the first call is graded.

    No tool expected: correct iff no call. Valid JSON is then trivially true unless a call with
    malformed arguments was made. Every call (not just the first) is checked against `known`.
    """
    names = [c.get("name") or "" for c in tool_calls]
    extra: dict[str, Any] = {
        "needs_tool": case["expect"].get("tool") is not None,
        "n_calls": len(tool_calls),
        "unknown_tools": tuple(n for n in names if known is not None and n not in known),
        "text_tool_call": bool(_TEXT_CALL.search(content or "")),
    }
    expect = case["expect"]
    want_tool: str | None = expect.get("tool")
    first = tool_calls[0] if tool_calls else None

    args: Any = None
    valid = True
    if first is not None:
        raw = first.get("arguments", "")
        if isinstance(raw, dict):
            args = raw
        else:
            try:
                args = json.loads(raw) if str(raw).strip() else {}
            except json.JSONDecodeError:
                valid = False
                args = raw
        if valid and not isinstance(args, dict):
            valid = False
    called = first.get("name") if first else None

    if want_tool is None:
        ok = first is None
        return CaseScore(case["id"], valid, ok, ok, called, args, **extra)

    if first is None:
        return CaseScore(case["id"], False, False, False, None, None, **extra)

    correct_tool = called == want_tool
    correct_args = False
    if correct_tool and valid and isinstance(args, dict):
        specs: dict[str, dict[str, Any]] = expect.get("args", {})
        correct_args = all(match_value(s, k in args, args.get(k)) for k, s in specs.items())
    return CaseScore(case["id"], valid, correct_tool, correct_args, called, args, **extra)


def aggregate(scores: list[CaseScore]) -> dict[str, Any]:
    """Overall rates (as before), then split: cases that need a tool, cases that need none."""
    n = len(scores) or 1
    need = [s for s in scores if s.needs_tool]
    none = [s for s in scores if not s.needs_tool]
    return {
        "n": len(scores),
        "valid_json": sum(s.valid_json for s in scores) / n,
        "correct_tool": sum(s.correct_tool for s in scores) / n,
        "correct_args": sum(s.correct_args for s in scores) / n,
        "needs_tool": {
            "n": len(need),
            "correct_tool": sum(s.correct_tool for s in need) / (len(need) or 1),
            "correct_args": sum(s.correct_args for s in need) / (len(need) or 1),
        },
        "no_tool": {
            "n": len(none),
            "no_call": sum(s.n_calls == 0 for s in none) / (len(none) or 1),
        },
        # no-tool cases where the model called something anyway
        "unneeded_calls": [s.id for s in none if s.n_calls],
        # every call naming a tool that isn't attached, on any case
        "unknown_tool_calls": [f"{s.id}:{t}" for s in scores for t in s.unknown_tools],
        "text_tool_calls": [s.id for s in scores if s.text_tool_call],
    }


def run_tools_eval(
    base_url: str, limit: int | None = None, *, system: str = VOICE_SYSTEM
) -> dict[str, Any]:
    tools = load_tools()
    known = {t["function"]["name"] for t in tools}
    cases = load_jsonl(CASES_PATH)[:limit]
    scores: list[CaseScore] = []
    raw: list[dict[str, Any]] = []
    for case in cases:
        resp = chat(
            base_url,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": case["prompt"]},
            ],
            tools=tools,
            max_tokens=256,
        )
        msg = resp["choices"][0]["message"]
        calls = [
            {"name": c["function"]["name"], "arguments": c["function"].get("arguments", "")}
            for c in msg.get("tool_calls") or []
        ]
        scores.append(score_case(case, calls, known, msg.get("content") or ""))
        raw.append({"id": case["id"], "content": msg.get("content"), "tool_calls": calls})
    return {"summary": aggregate(scores), "cases": [s.to_dict() for s in scores], "raw": raw}

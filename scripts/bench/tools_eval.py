"""Tool-calling eval: valid JSON, correct tool, correct arguments."""

from __future__ import annotations

import json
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
    """Match one argument against its spec. Keys: eq, approx(+tol), contains, one_of, present;
    `optional: true` passes when the argument is absent."""
    if not present:
        return bool(spec.get("optional", False))
    if "eq" in spec:
        want = spec["eq"]
        if _num(want) is not None and not isinstance(want, str):
            got = _num(actual)
            return got is not None and got == _num(want)
        return str(actual).strip().lower() == str(want).strip().lower()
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def score_case(case: dict[str, Any], tool_calls: list[dict[str, Any]]) -> CaseScore:
    """Score the model's tool calls for one case. Only the first call is graded.

    No tool expected: correct iff no call. Valid JSON is then trivially true unless a call with
    malformed arguments was made.
    """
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
        return CaseScore(case["id"], valid, ok, ok, called, args)

    if first is None:
        return CaseScore(case["id"], False, False, False, None, None)

    correct_tool = called == want_tool
    correct_args = False
    if correct_tool and valid and isinstance(args, dict):
        specs: dict[str, dict[str, Any]] = expect.get("args", {})
        correct_args = all(match_value(s, k in args, args.get(k)) for k, s in specs.items())
    return CaseScore(case["id"], valid, correct_tool, correct_args, called, args)


def aggregate(scores: list[CaseScore]) -> dict[str, float]:
    n = len(scores) or 1
    return {
        "n": len(scores),
        "valid_json": sum(s.valid_json for s in scores) / n,
        "correct_tool": sum(s.correct_tool for s in scores) / n,
        "correct_args": sum(s.correct_args for s in scores) / n,
    }


def run_tools_eval(base_url: str, limit: int | None = None) -> dict[str, Any]:
    tools = load_tools()
    cases = load_jsonl(CASES_PATH)[:limit]
    scores: list[CaseScore] = []
    raw: list[dict[str, Any]] = []
    for case in cases:
        resp = chat(
            base_url,
            [
                {"role": "system", "content": VOICE_SYSTEM},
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
        scores.append(score_case(case, calls))
        raw.append({"id": case["id"], "content": msg.get("content"), "tool_calls": calls})
    return {"summary": aggregate(scores), "cases": [s.to_dict() for s in scores], "raw": raw}

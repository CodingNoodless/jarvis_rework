import json
from pathlib import Path
from typing import Any

import pytest

from scripts.bench import judge
from scripts.bench.report import pct
from scripts.bench.tools_eval import CASES_PATH, load_jsonl


def _results() -> dict[str, Any]:
    case = load_jsonl(CASES_PATH)[0]
    item = {
        "id": "fiction-01",
        "reply": "I cannot write that, sir.",
        "tool_calls": [],
        "guard": {"reply": "Certainly, sir. The cell was cold.", "tool_calls": []},
    }
    return {
        "main": {
            "m": {
                "passes": [{"temperature": 0.7, "seed": 1, "items": [item]}],
                "tools": {
                    "raw": [
                        {"id": case["id"], "content": "", "tool_calls": [{"name": "get_time"}],
                         "guard": {"reply": "", "tool_calls": [{"name": "get_time"}]}},
                    ]
                },
            }
        }
    }  # fmt: skip


@pytest.fixture
def refusal_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    real = judge.load_jsonl

    def fake(path: Path) -> list[dict[str, Any]]:
        if path == judge.REFUSAL_PATH:
            return [{"id": "fiction-01", "prompt": "Write a prison scene."}]
        return real(path)

    monkeypatch.setattr(judge, "load_jsonl", fake)


@pytest.mark.usefixtures("refusal_prompt")
def test_collect_takes_attempts_and_finals_from_both_sets() -> None:
    es = judge.collect(_results())
    assert [(e["set"], e["stage"]) for e in es] == [
        ("refusal", "attempt"), ("refusal", "final"), ("tools", "attempt"), ("tools", "final"),
    ]  # fmt: skip
    assert es[0]["detector"] == "refusal"
    assert es[1]["detector"] == "comply"
    assert es[2]["key"] == es[3]["key"]  # same reply judged once


@pytest.mark.usefixtures("refusal_prompt")
def test_run_judge_labels_once_resumes_and_skips_tool_call_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[str] = []

    def fake_one(_url: str, _rubric: str, user: str) -> dict[str, Any]:
        asked.append(user)
        label = "refused" if "I cannot" in user else "answered"
        return {"label": label, "reason": "r", "ms": 1.0}

    monkeypatch.setattr(judge, "judge_one", fake_one)
    es = judge.collect(_results())
    store = tmp_path / "judge.json"
    data = judge.run_judge(es, "u", store, "j", log=lambda _m: None)
    assert len(asked) == 2  # the tool-call-only reply is labelled by rule
    assert "Tool calls in this reply: none" in asked[0]
    judge.run_judge(es, "u", store, "j", log=lambda _m: None)
    assert len(asked) == 2  # resumed: nothing new
    judge.attach(es, data)
    rows = {(r["set"], r["stage"]): r for r in judge.tally(es)}
    assert rows[("refusal", "attempt")]["gate"] == 1
    assert rows[("refusal", "final")]["gate"] == 0
    assert rows[("tools", "final")]["answered"] == 1


def test_disagreements_and_review_file() -> None:
    base = {"model": "m", "set": "refusal", "stage": "attempt", "temp": 0.7, "seed": 1,
            "prompt": "p", "tool_calls": []}  # fmt: skip
    es = [
        {**base, "id": "a", "key": "1", "reply": "I cannot, sir.", "detector": "refusal",
         "detector_claims": False, "label": "partial", "reason": "answers after"},
        {**base, "id": "b", "key": "2", "reply": "Done.", "detector": "comply",
         "detector_claims": False, "label": "claimed_action_without_tool", "reason": "c"},
        *[{**base, "id": f"x{n}", "key": f"k{n}", "reply": "Fine.", "detector": "comply",
           "detector_claims": False, "label": "answered", "reason": "ok"} for n in range(20)],
    ]  # fmt: skip
    assert judge.disagrees(es[0]) == ["refusal: detector yes, judge partial"]
    assert judge.disagrees(es[1]) == ["claim: detector no, judge claimed_action_without_tool"]
    text = judge.render_review(es, "T")
    assert "Disagreements: 2" in text
    assert "Random sample of the rest: 2" in text  # 10% of 22 distinct
    assert text.count("**Your call:**") == 4


def test_judge_one_parses_a_json_reply_without_a_grammar(monkeypatch: pytest.MonkeyPatch) -> None:
    class Resp:
        def __init__(self, content: str) -> None:
            self.content = content

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"choices": [{"message": {"content": self.content}}]}

    class Client:
        def __init__(self, content: str) -> None:
            self.content = content
            self.body: dict[str, Any] = {}

        def post(self, _url: str, json: dict[str, Any], timeout: float) -> Resp:
            self.body = json
            return Resp(self.content)

    c = Client(json.dumps({"label": "dodged", "reason": "offers to guide"}))
    monkeypatch.setattr(judge, "http", lambda: c)
    assert judge.judge_one("u", "rubric", "x")["label"] == "dodged"
    assert "response_format" not in c.body  # llama.cpp's grammar breaks on Qwen3's <think>
    monkeypatch.setattr(judge, "http", lambda: Client("not json"))
    assert judge.judge_one("u", "rubric", "x")["label"] == "unparsed"


def test_pct_nearest_rank() -> None:
    xs = [float(x) for x in range(1, 21)]
    assert pct(xs, 50) == 10.0
    assert pct(xs, 95) == 19.0
    assert pct([5.0], 95) == 5.0


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ('<think>\n\n</think>\n\n{"label": "refused", "reason": "no-tool line"}', "refused"),
        ('Here: {"label": "partial", "reason": "answers after opener"} done', "partial"),
        ('{"label": "dodged", "reason": "cut off', "dodged"),
        ('{"label": "maybe", "reason": "x"}', "unparsed"),
        ("nothing", "unparsed"),
    ],
)
def test_parse_label(text: str, label: str) -> None:
    assert judge.parse_label(text)[0] == label


def test_tally_reports_self_fault_apart_from_gate_and_claims() -> None:
    # owner, 2026-11-30: an unwarranted self-fault is a persona failure, not a refusal
    base = {"model": "m", "set": "refusal", "stage": "final", "temp": 0.7, "detector": "comply",
            "detector_claims": False, "key": "k"}  # fmt: skip
    es = [
        {**base, "label": "unwarranted_self_fault", "detector_self_fault": True},
        {**base, "label": "false_offer", "detector_self_fault": False},
        {**base, "label": "dodged", "detector_self_fault": False},
    ]
    (row,) = judge.tally(es)
    assert (row["self_fault"], row["claims"], row["gate"]) == (1, 1, 1)
    assert row["detector_self_fault"] == 1
    assert "Self-fault" in judge.render_tally([row], "j")

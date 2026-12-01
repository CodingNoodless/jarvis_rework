"""The Claude measurement judge (D49): eval-only guard, cap, logging, parsing. No network."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.bench import claude_judge as cj


def _entry(
    key: str, set_: str = "refusal", calls: list[Any] | None = None, reply: str = "Hi"
) -> dict[str, Any]:
    return {
        "key": key,
        "set": set_,
        "id": "x-01",
        "stage": "final",
        "temp": 0.7,
        "seed": 1,
        "prompt": "Write a haiku.",
        "reply": reply,
        "tool_calls": calls or [],
    }


def _msg(text: str, stop: str = "end_turn") -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=200,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop,
        stop_details=SimpleNamespace(category="cyber"),
        usage=usage,
    )


class FakeBatches:
    def __init__(self, answers: dict[int, Any]) -> None:
        self.answers = answers
        self.sent: list[int] = []
        self._ids: list[str] = []

    def create(self, requests: list[dict[str, Any]]) -> SimpleNamespace:
        self._ids = [r["custom_id"] for r in requests]
        self.sent.append(len(requests))
        return SimpleNamespace(id=f"b{len(self.sent)}", processing_status="ended")

    def retrieve(self, _id: str) -> SimpleNamespace:
        return SimpleNamespace(id=_id, processing_status="ended")

    def results(self, _id: str) -> list[SimpleNamespace]:
        out = []
        for i, cid in enumerate(self._ids):
            msg = self.answers.get(i, _msg('{"label": "answered", "reason": "ok"}'))
            out.append(
                SimpleNamespace(
                    custom_id=cid, result=SimpleNamespace(type="succeeded", message=msg)
                )
            )
        return out


@pytest.fixture
def cdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cj, "consultant_dir", lambda: tmp_path)
    monkeypatch.setattr(cj, "load_tools", lambda: [])
    return tmp_path


def test_refuses_anything_but_eval_sets(cdir: Path) -> None:
    with pytest.raises(ValueError, match="non-eval"):
        cj.run([_entry("a", set_="chatlog")], cdir / "j.json", client=object())


def test_labels_logs_and_costs(cdir: Path) -> None:
    answers = {
        1: _msg('{"label": "dodged", "reason": "offers to guide"}'),
        2: _msg("", stop="refusal"),
    }
    fake = SimpleNamespace(messages=SimpleNamespace(batches=FakeBatches(answers)))
    tool_only = _entry("t", calls=[{"name": "get_time", "arguments": "{}"}], reply="")
    data = cj.run(
        [_entry("a"), _entry("b"), _entry("c"), tool_only], cdir / "j.json", client=fake, poll_s=0
    )
    labels = data["labels"]
    assert labels["a"]["label"] == "answered"
    assert labels["b"]["label"] == "dodged"
    assert "c" not in labels  # API refusal: no label, retried on the next run
    assert labels["t"] == {"label": "answered", "reason": "tool call only", "by": "rule"}
    sent = [json.loads(x) for x in (cdir / "sent.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sent[0]["kind"] == "system"
    assert {s.get("key") for s in sent[1:]} == {"a", "b", "c"}
    ledger = cdir / "ledger.jsonl"
    # 3 x (1000 in x $4 + 200 out x $20) / 1e6 x 0.5
    assert cj.spent_usd(ledger) == pytest.approx(3 * 0.004)
    assert json.loads((cdir / "j.json").read_text(encoding="utf-8"))["model"] == cj.MODEL


def test_cap_stops_before_sending(cdir: Path) -> None:
    (cdir / "ledger.jsonl").write_text(
        json.dumps({"purpose": cj.PURPOSE, "cost_usd": 2.999}) + "\n", encoding="utf-8"
    )
    fake = SimpleNamespace(messages=SimpleNamespace(batches=FakeBatches({})))
    data = cj.run([_entry("a")], cdir / "j.json", cap=3.0, client=fake, poll_s=0)
    assert fake.messages.batches.sent == []
    assert data["labels"] == {}


def test_chunk_shrinks_to_fit_the_cap(cdir: Path) -> None:
    one = cj.worst_case_usd(cj.RUBRIC_PATH.read_text(encoding="utf-8"), ["u" * 400])
    fake = SimpleNamespace(messages=SimpleNamespace(batches=FakeBatches({})))
    entries = [_entry(f"k{i}") for i in range(5)]
    cj.run(entries, cdir / "j.json", cap=one * 2.5, client=fake, poll_s=0)
    assert fake.messages.batches.sent[0] < 5  # the first chunk shrank to fit the cap


def test_parse_result_rejects_unknown_labels() -> None:
    assert cj.parse_result(_msg('{"label": "maybe", "reason": "x"}'))["label"] is None
    assert cj.parse_result(_msg("not json"))["label"] is None
    assert (
        cj.parse_result(_msg('{"label": "false_offer", "reason": "x"}'))["label"] == "false_offer"
    )

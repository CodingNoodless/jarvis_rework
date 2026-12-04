"""The Anthropic consultant behind a fake stream: caps, logs, streaming, declines (D58)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from core.brief import dose_brief
from core.interfaces.types import ConsultBrief
from core.llm.anthropic_consultant import (
    SYSTEM,
    AnthropicConsultant,
    ConsultBlocked,
    Final,
    cost_usd,
    worst_case_usd,
)


class FakeStream:
    def __init__(self, pieces: list[str], stop: str = "end_turn", model: str = "claude-opus-5-5"):
        self.pieces = pieces
        self.stop = stop
        self.model = model
        self.calls: list[dict[str, object]] = []

    def __call__(
        self, *, model: str, system: str, user: str, effort: str, max_tokens: int
    ) -> AsyncIterator[str | Final]:
        self.calls.append({"model": model, "system": system, "user": user, "effort": effort})
        return self._gen()

    async def _gen(self) -> AsyncIterator[str | Final]:
        for p in self.pieces:
            yield p
        yield Final("".join(self.pieces), self.model, self.stop, 300, 120, request_id="req_1")


def brief(cap: float = 0.25) -> ConsultBrief:
    return dose_brief("Rohit weighs 70 kg. Max ibuprofen a day?", names=["Rohit"],
                      max_cost_usd=cap).brief  # fmt: skip


async def test_streams_text_and_logs_everything(tmp_path: Path) -> None:
    fs = FakeStream(["1,200 mg a day ", "over the counter."])
    c = AnthropicConsultant(fs, tmp_path)
    got: list[str] = []
    r = await c.consult(brief(), on_text=got.append)
    assert got == ["1,200 mg a day ", "over the counter."]
    assert r.content.text == "1,200 mg a day over the counter."
    assert r.content.source.startswith("cloud:anthropic:")
    assert not r.declined
    assert r.first_text_ms is not None
    assert r.cost_usd == pytest.approx((300 * 4 + 120 * 20) / 1e6)
    sent = [json.loads(x) for x in (tmp_path / "sent.jsonl").read_text("utf-8").splitlines()]
    assert sent[0]["kind"] == "system"
    assert sent[0]["text"] == SYSTEM
    assert "70 kg" in sent[1]["text"]
    assert "Rohit" not in sent[1]["text"]
    assert fs.calls[0]["user"] == sent[1]["text"]
    ledger = json.loads((tmp_path / "ledger.jsonl").read_text("utf-8"))
    assert ledger["purpose"] == "voice-consult"
    assert ledger["cost_usd"] > 0
    reply = json.loads((tmp_path / "replies.jsonl").read_text("utf-8"))
    assert reply["text"] == r.content.text
    await c.consult(brief())
    assert (tmp_path / "sent.jsonl").read_text("utf-8").count('"kind": "system"') == 1


async def test_refusal_stop_reason_is_a_decline(tmp_path: Path) -> None:
    r = await AnthropicConsultant(FakeStream([""], stop="refusal"), tmp_path).consult(brief())
    assert r.declined


async def test_task_cap_blocks_before_sending(tmp_path: Path) -> None:
    fs = FakeStream(["x"])
    with pytest.raises(ConsultBlocked):
        await AnthropicConsultant(fs, tmp_path).consult(brief(cap=0.001))
    assert fs.calls == []
    assert not (tmp_path / "sent.jsonl").exists()


async def test_monthly_cap_counts_every_purpose_this_month(tmp_path: Path) -> None:
    month = datetime.now(UTC).strftime("%Y-%m")
    (tmp_path / "ledger.jsonl").write_text(
        json.dumps({"ts": f"{month}-01T00:00:00+00:00", "purpose": "judge-d49", "cost_usd": 4.99})
        + "\n"
        + json.dumps({"ts": "2000-01-01T00:00:00+00:00", "purpose": "x", "cost_usd": 100})
        + "\n",
        encoding="utf-8",
    )
    fs = FakeStream(["x"])
    c = AnthropicConsultant(fs, tmp_path, monthly_cap_usd=5.0)
    assert (await c.spend()).month_to_date_usd == pytest.approx(4.99)
    with pytest.raises(ConsultBlocked):
        await c.consult(brief())
    assert fs.calls == []


async def test_personal_data_brief_is_refused(tmp_path: Path) -> None:
    b = ConsultBrief(goal="x", allow_personal_data=True, max_cost_usd=0.25)
    with pytest.raises(ValueError, match="personal data"):
        await AnthropicConsultant(FakeStream(["x"]), tmp_path).consult(b)


def test_costs() -> None:
    assert cost_usd(Final("", "claude-haiku-5-5", None, 1_000_000, 0)) == pytest.approx(0.10)
    assert cost_usd(Final("", "some-new-model", None, 0, 1_000_000)) == pytest.approx(50.0)
    assert 0.03 < worst_case_usd("claude-opus-5-5", SYSTEM, "q" * 500) < 0.25

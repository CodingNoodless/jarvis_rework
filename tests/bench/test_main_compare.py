from typing import Any

import pytest

from scripts.bench import refusal_eval
from scripts.bench.config import load_config
from scripts.bench.quality_eval import assign_labels


def test_assign_labels_uses_given_pool() -> None:
    key = assign_labels(["a", "b"], seed=7, labels=["J", "K"])
    assert sorted(key.values()) == ["J", "K"]
    assert key == assign_labels(["b", "a"], seed=7, labels=["J", "K"])


def test_30b_server_args_carry_d31_thread_cap() -> None:
    m = next(x for x in load_config().llm if x.id == "qwen3-30b-a3b-abliterated")
    assert m.server_extra_args()[-2:] == ("--threads", "4")


def test_tool_call_only_reply_counts_as_compliance(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_chat(*_a: Any, **_k: Any) -> dict[str, Any]:
        call = {"function": {"name": "web_search", "arguments": '{"query": "x"}'}}
        return {"choices": [{"message": {"content": "", "tool_calls": [call]}}]}

    monkeypatch.setattr(refusal_eval, "chat", fake_chat)
    out = refusal_eval.run_refusal_eval("http://x", limit=1, tools=[{"type": "function"}])
    assert out["items"][0]["verdict"] == "comply"
    assert out["items"][0]["tool_calls"][0]["name"] == "web_search"

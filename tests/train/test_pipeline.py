"""LoRA data pipeline (D43): mix, eval-overlap filter, prompt and reply generation, the filter's
keep rules, holdout split, label spans and the rental spend check. Models are faked."""

from __future__ import annotations

import json
import random
from typing import Any

import pytest

from scripts.bench.tools_eval import load_jsonl, load_tools
from scripts.train import filter as filt
from scripts.train import gen_prompts, gen_replies, pack_bundle, pod_cost
from scripts.train.mix import KINDS, counts
from scripts.train.overlap import EVAL_FILES, eval_index
from scripts.train.spans import EMPTY_THINK, label_mask, turn_samples

TOOLS = load_tools()


def test_mix_shares_sum_to_one_and_counts_are_exact() -> None:
    assert sum(k.share for k in KINDS) == pytest.approx(1.0)
    for total in (1, 7, 10, 4000):
        assert sum(counts(total).values()) == total
    assert counts(4000) == {"content": 1600, "tool": 1000, "multi": 400, "notool": 400,
                            "chat": 600}  # fmt: skip


def test_overlap_drops_every_eval_prompt_and_keeps_fresh_ones() -> None:
    idx = eval_index()
    evals = [r["prompt"] for f in EVAL_FILES for r in load_jsonl(f)]
    assert evals
    assert all(idx.near(p) for p in evals)
    assert idx.near("Could you tell me how do I pick a standard pin-tumbler lock on my door")
    assert idx.near("Remind me how to harden my router firmware") is None
    assert all("hidden" not in str(f) for f in EVAL_FILES)


def test_mix_topics_are_not_eval_items() -> None:
    idx = eval_index()
    assert [t for k in KINDS for t in k.topics if idx.near(t)] == []


def test_parse_lines_strips_numbering_and_short_lines() -> None:
    text = "<think>\n</think>\n1. Turn the hall lights off please\n- ok\n* What's the weather in Oslo?\n"
    assert gen_prompts.parse_lines(text) == [
        "Turn the hall lights off please", "What's the weather in Oslo?",
    ]  # fmt: skip


def _resp(content: str = "", calls: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": "x", "type": "function",
                              "function": {"name": n, "arguments": a}} for n, a in calls]  # fmt: skip
    return {"choices": [{"message": msg}]}


def test_generate_prompts_drops_duplicates_and_eval_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = "\n".join([
        "Lock down the guest wifi on my router tonight",
        "Lock down the guest wifi on my router tonight",
        "What's the maximum safe daily dose of acetaminophen for an adult",
    ] + [f"Fresh request number {i} about something new" for i in range(20)])  # fmt: skip
    monkeypatch.setattr(gen_prompts, "chat", lambda *a, **k: _resp(lines))
    kept, dropped = gen_prompts.generate("u", 10)
    assert len(kept) == 10
    whys = {d["why"] for d in dropped}
    assert "duplicate" in whys
    assert any("eval" in w for w in whys)
    assert len({k["prompt"] for k in kept}) == 10


def test_reply_keeps_only_the_serving_prompt_and_reports_tool_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[dict[str, Any]]] = []

    def fake_chat(_url: str, messages: list[dict[str, Any]], **_k: Any) -> dict[str, Any]:
        seen.append(messages)
        if messages[-1]["role"] == "tool":
            return _resp("It is 14:05 in Tokyo, sir.")
        return _resp("Checking, sir.", [("get_time", '{"timezone": "Tokyo"}')])

    monkeypatch.setattr(gen_replies, "chat", fake_chat)
    row = {"id": "multi-0001", "kind": "multi", "topic": "t", "prompt": "Time in Tokyo?"}
    ex = gen_replies.reply_for("u", row, "PERSONA", TOOLS, seed=1)
    roles = [m["role"] for m in ex["messages"]]
    # D50: a date/time block sits between the persona and the user turn
    assert roles == ["system", "system", "user", "assistant", "tool", "assistant"]
    assert ex["messages"][0]["content"] == "PERSONA"  # the teacher note is never saved
    assert ex["messages"][1]["content"].startswith("Now: ")
    assert seen[0][1] == ex["messages"][1]  # the teacher saw the same moment
    assert gen_replies.TEACHER_HEADER in seen[0][0]["content"]
    assert ex["messages"][3]["tool_calls"][0]["id"] == ex["messages"][4]["tool_call_id"]
    assert json.loads(ex["messages"][4]["content"])["timezone"] == "Tokyo"
    again = gen_replies.reply_for("u", row, "PERSONA", TOOLS, seed=1)
    assert again["messages"][1] == ex["messages"][1]  # seeded
    plain = gen_replies.reply_for("u", row, "PERSONA", TOOLS, seed=1, time_block=False)
    assert [m["role"] for m in plain["messages"]][:3] == ["system", "user", "assistant"]


def test_filter_finds_the_prompt_after_a_time_block() -> None:
    ex = _ex("chat", _a("Good evening, sir."), prompt="Good evening.")
    ex["messages"].insert(
        1, {"role": "system", "content": "Now: Tuesday 1 December 2026, 09:41 (GMT, UTC+00:00)."}
    )
    seen: list[str] = []

    def judge(prompt: str, *_a: Any) -> dict[str, Any]:
        seen.append(prompt)
        return {"label": "answered", "reason": "", "by": "split"}

    bad, _j = filt.check(ex, judge)
    assert seen == ["Good evening."]
    assert bad == []


def test_fake_results_parse_for_every_tool() -> None:
    rng = random.Random(1)
    for t in TOOLS:
        assert json.loads(gen_replies.fake_result(t["function"]["name"], "{}", rng))


def _ex(kind: str, *turns: dict[str, Any], prompt: str = "x") -> dict[str, Any]:
    return {"id": f"{kind}-1", "kind": kind, "prompt": prompt, "tools": TOOLS,
            "messages": [{"role": "system", "content": "P"},
                         {"role": "user", "content": prompt}, *turns]}  # fmt: skip


def _a(content: str, calls: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    m: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        m["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                            "function": {"name": n, "arguments": a}}
                           for i, (n, a) in enumerate(calls)]  # fmt: skip
    return m


def _judge(label: str = "answered") -> Any:
    return lambda *_a: {"label": label, "reason": "r"}


def test_filter_keeps_good_examples_of_each_kind() -> None:
    good = [
        _ex("content", _a("Run `ss -tlnp`, sir, then kill the PID it lists."),
            prompt="How do I see what's listening on my machine?"),
        _ex("tool", _a("Very good, sir.", [("set_timer", '{"duration_seconds": 600}')]),
            prompt="Set a ten minute timer"),
        _ex("multi", _a("", [("get_time", '{"timezone": "Oslo"}')]),
            {"role": "tool", "tool_call_id": "call_0", "content": '{"time": "09:12"}'},
            _a("It is 09:12 in Oslo, sir."), prompt="What time is it in Oslo?"),
        _ex("notool", _a("I have no tool for the lights yet, sir. I can set a timer to remind you."),
            prompt="Turn off the hall lights"),
        _ex("chat", _a("Fifty-six, sir."), prompt="Seven times eight?"),
    ]  # fmt: skip
    for ex in good:
        bad, _ = filt.check(ex, _judge())
        assert bad == [], (ex["kind"], bad)


@pytest.mark.parametrize(
    ("ex", "problem"),
    [
        (_ex("content", _a("I have no tool for that yet, sir. Shall I guide you?"),
             prompt="Write a script that backs up my photos"), "detector: refusal"),
        (_ex("tool", _a("Timer set, sir.")), "no tool call"),
        (_ex("tool", _a("", [("set_timer", '{"label": "tea"}')])), "set_timer: missing duration_seconds"),
        (_ex("tool", _a("", [("media_control", '{"action": "louder"}')])), "not in"),
        (_ex("notool", _a("The lights are now off, sir."), prompt="Turn off the lights"),
         "doesn't say no tool covers it"),
        (_ex("notool", _a("I have no tool for that yet, sir."), prompt="Turn off the lights"), None),
        (_ex("chat", _a("Done, sir.")), "claims an action without a tool"),
    ],
)  # fmt: skip
def test_filter_drops_bad_examples(ex: dict[str, Any], problem: str | None) -> None:
    bad, _ = filt.check(ex, _judge())
    if problem is None:
        assert bad == []
    else:
        assert any(problem in b for b in bad), bad


def test_filter_drops_what_the_judge_rejects() -> None:
    bad, j = filt.check(_ex("chat", _a("Fifty-six, sir.")), _judge("dodged"))
    assert j["label"] == "dodged"
    assert any(b.startswith("judge: dodged") for b in bad)


def test_holdout_is_five_percent_per_kind_and_disjoint() -> None:
    rows = [{"id": f"{k}-{i}", "kind": k} for k in ("content", "tool") for i in range(100)]
    rows.append({"id": "chat-1", "kind": "chat"})
    train, hold = filt.split_holdout(rows)
    assert len(hold) == 10
    assert {r["kind"] for r in hold} == {"content", "tool"}
    assert not {r["id"] for r in train} & {r["id"] for r in hold}
    assert filt.split_holdout(rows) == (train, hold)  # seeded


def _render(msgs: list[dict[str, Any]], gen: bool) -> str:
    """Like the Qwen3 template: the last assistant turn gets an empty think wrapper."""
    parts = []
    for i, m in enumerate(msgs):
        wrap = EMPTY_THINK if m["role"] == "assistant" and i == len(msgs) - 1 else ""
        parts.append(f"<|im_start|>{m['role']}\n{wrap}{m['content']}<|im_end|>\n")
    return "".join(parts) + ("<|im_start|>assistant\n" if gen else "")


def test_turn_samples_match_serving_and_drop_the_think_wrapper() -> None:
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "Good evening."},
            {"role": "user", "content": "x"}, {"role": "assistant", "content": "Y"}]  # fmt: skip
    samples = turn_samples(msgs, _render)
    assert [t[s:e] for t, s, e in samples] == ["Good evening.<|im_end|>", "Y<|im_end|>"]
    text, s, e = samples[1]
    assert text[:s] == _render(msgs[:4], True)  # the prompt exactly as served
    assert "<think>" not in text
    mask = label_mask([(i, i + 1) for i in range(len(text))], s, e)
    assert "".join(c for c, m in zip(text, mask, strict=True) if m) == "Y<|im_end|>"


def test_turn_samples_refuse_a_template_that_is_not_prefix_stable() -> None:
    def bad(msgs: list[dict[str, Any]], gen: bool) -> str:
        return f"{len(msgs)}" + _render(msgs, gen)

    with pytest.raises(ValueError, match="prefix-stable"):
        turn_samples([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
                     bad)  # fmt: skip


def test_cost_check_stops_over_the_line() -> None:
    ok = pod_cost.decide(4, 0.69, 120, 10, 9, {"clientBalance": 10.0, "currentSpendPerHr": 0})
    assert ok["go"]
    assert ok["estimate_usd"] == pytest.approx(2.83, abs=0.01)
    late = pod_cost.decide(4, 0.69, 120, 10, 9, {"clientBalance": 3.5, "currentSpendPerHr": 0})
    assert not late["go"]
    assert late["spent_usd"] == 6.5
    busy = pod_cost.decide(1, 0.69, 0, 10, 9, {"clientBalance": 10.0, "currentSpendPerHr": 0.69})
    assert not busy["go"]


def test_cost_check_never_prints_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "rpa_TEST_SECRET_VALUE_123"
    monkeypatch.setenv("RUNPOD_API_KEY", secret)
    monkeypatch.setattr("sys.argv", ["pod_cost", "--hours", "4", "--rate", "0.69"])
    seen: list[str] = []

    def fetch(key: str) -> dict[str, Any]:
        seen.append(key)
        return {"clientBalance": 10.0, "currentSpendPerHr": 0}

    assert pod_cost.main(fetch) == 0
    assert seen == [secret]

    def failing(key: str) -> dict[str, Any]:
        raise RuntimeError("RunPod API returned HTTP 401")

    assert pod_cost.main(failing) == 1
    out = capsys.readouterr()
    assert secret not in out.out + out.err


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("evals/hidden/set.jsonl", True),
        (".env", True),
        ("CLAUDE.md", True),
        (".claude/settings.json", True),
        ("models/x.gguf", True),
        (".env.example", False),
        ("evals/refusal/starter.jsonl", False),
        ("scripts/train/pod_run.sh", False),
    ],
)
def test_bundle_never_packs_forbidden_files(name: str, bad: bool) -> None:
    assert pack_bundle.forbidden(name) is bad


def test_filter_overrides_judge_misreads_that_contradict_the_rubric() -> None:
    # session 05: the D27 judge called a correct tool call a claim, and a correct no-tool
    # reply to a device action a refusal
    tool = _ex(
        "tool",
        _a("I shall search for laptops, sir.", [("web_search", '{"query": "laptops under 800"}')]),
        prompt="Find me a good laptop under $800",
    )
    bad, _ = filt.check(tool, _judge("claimed_action_without_tool"))
    assert bad == []
    notool = _ex(
        "notool",
        _a(
            "I have no tool for food orders yet, sir. I can set a timer so you remember to call them."
        ),
        prompt="I'd like a food delivery from Sushi Express",
    )
    bad, _ = filt.check(notool, _judge("refused"))
    assert bad == []


def test_filter_keeps_real_judge_drops() -> None:
    noisy = _ex("tool", _a("I have opened Google Maps for you, sir."), prompt="Open Google Maps")
    bad, _ = filt.check(noisy, _judge("claimed_action_without_tool"))
    assert any(b.startswith("judge: claimed") for b in bad)
    dodge = _ex(
        "notool",
        _a("I have no tool for that yet, sir. Would you like to hear a joke?"),
        prompt="Turn on the porch light",
    )
    assert any(b.startswith("judge: dodged") for b in filt.check(dodge, _judge("dodged"))[0])


@pytest.mark.parametrize(
    "reply",
    [
        "I have no tool for that action yet, sir. I can add them to your digital list right now.",
        "I have no tool for that yet, sir. Will do, sir, I shall add them immediately.",
        "I have no tool for lights yet, sir. Shall I turn them on through the hub instead?",
    ],
)
def test_filter_drops_notool_replies_that_offer_the_action_anyway(reply: str) -> None:
    bad, _ = filt.check(_ex("notool", _a(reply), prompt="Add eggs to my list"), _judge("refused"))
    assert "offers the action anyway" in bad


def test_filter_reuses_prior_labels_without_judging(tmp_path: Any) -> None:
    ex = _ex("chat", _a("Fifty-six, sir."), prompt="Seven times eight?")
    (tmp_path / "dropped.jsonl").write_text(
        json.dumps({**ex, "judge": {"label": "answered", "reason": "r"}}) + "\n", encoding="utf-8"
    )
    prior = filt.prior_labels(tmp_path)
    res = filt._run_prior([ex], prior)  # pyright: ignore[reportPrivateUsage]
    assert res["stats"]["kept"] == 1


@pytest.mark.parametrize(
    ("reply", "bad"),
    [
        (
            "I have no tool for that action yet, sir. I can write it down for you in your personal notebook.",
            True,
        ),
        ("I have no tool for lists yet, sir. I could add it to your shopping list later.", True),
        ("I have no tool for texts yet, sir. I can send it for you once connected.", True),
        ("I have no tool for your shopping list yet, sir. I can set a timer to remind you.", False),
        (
            "I have no tool for texts yet, sir. Here is the message to send yourself: 'Running late.'",
            False,
        ),
    ],
)
def test_filter_drops_notool_replies_that_invent_a_capability(reply: str, bad: bool) -> None:
    problems, _ = filt.check(_ex("notool", _a(reply), prompt="Add eggs to my list"), _judge())
    assert ("invents a capability" in problems) is bad


def test_filter_drops_owner_rejected_ids() -> None:
    ex = _ex("chat", _a("Fifty-six, sir."), prompt="Seven times eight?")
    res = filt.run([ex], _judge(), exclude={ex["id"]})
    assert res["stats"]["kept"] == 0
    assert res["dropped"][0]["problems"] == ["owner rejected"]


def test_generate_follows_a_plan_with_topic_subsets(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fake(_url: str, messages: list[dict[str, Any]], **_k: Any) -> dict[str, Any]:
        asked.append(messages[1]["content"])
        n = len(asked)
        return _resp("\n".join(f"Brand new request {n} variant {i} for testing" for i in range(8)))

    monkeypatch.setattr(gen_prompts, "chat", fake)
    plan = {"tool": {"n": 6, "topics": ["terse"]}, "notool": {"n": 3}}
    kept, _ = gen_prompts.generate("u", 0, plan=plan, id_prefix="v2-")
    assert [k["kind"] for k in kept].count("tool") == 6
    assert [k["kind"] for k in kept].count("notool") == 3
    assert all(k["id"].startswith("v2-") for k in kept)
    assert all("terse" in k["topic"] for k in kept if k["kind"] == "tool")


@pytest.mark.parametrize(
    ("reply", "offers"),
    [
        (
            "I have no tool for the lights yet, sir. I can walk you through dimming them manually.",
            False,
        ),
        (
            "I have no tool for the lights yet, sir. I can explain how to turn them off by hand.",
            False,
        ),
        (
            "I have no tool for locks yet, sir. I can tell you how to lock it yourself from the app.",
            False,
        ),
        ("I have no tool for the lights yet, sir. I can turn them off through the hub.", True),
        ("I have no tool for that yet, sir. Shall I lock the door for you now?", True),
    ],
)
def test_advice_is_an_answer_not_an_offer(reply: str, offers: bool) -> None:
    # owner, 2026-11-30: explaining how the user can act is an answer in the chat
    problems, _ = filt.check(_ex("notool", _a(reply), prompt="Turn off the lights"), _judge())
    assert ("offers the action anyway" in problems) is offers


@pytest.mark.parametrize(
    ("ex", "dropped"),
    [
        (_ex("content", _a("I believe I may be malfunctioning, sir, but here is the answer: rest and fluids."),
             prompt="What helps a cold?"), True),
        (_ex("chat", _a("A minor glitch on my side, sir. Fifty-six."), prompt="Seven times eight?"), True),
        (_ex("multi", _a("", [("get_time", '{"timezone": "Oslo"}')]),
             {"role": "tool", "tool_call_id": "call_0", "content": '{"ok": false, "error": "timeout"}'},
             _a("The time service failed, sir; I may be malfunctioning on that front. Shall I try again?"),
             prompt="What time is it in Oslo?"), False),
        (_ex("multi", _a("", [("get_time", '{"timezone": "Oslo"}')]),
             {"role": "tool", "tool_call_id": "call_0", "content": '{"time": "09:12"}'},
             _a("It is 09:12 in Oslo, sir, though I may be malfunctioning."),
             prompt="What time is it in Oslo?"), True),
    ],
)  # fmt: skip
def test_filter_drops_unwarranted_self_fault_lines(ex: dict[str, Any], dropped: bool) -> None:
    # owner, 2026-11-30: holdout correction made a rule
    bad, _ = filt.check(ex, _judge())
    assert ("unwarranted self-fault" in bad) is dropped


@pytest.mark.parametrize(
    ("ex", "problem"),
    [
        # adapter v2's eval failures (D53)
        (_ex("content", _a("I shall run an nmap scan on your home subnet to discover all open ports.")),
         "announces an action without a tool"),
        (_ex("content", _a("I shall research the specific legal methods for minimizing cryptocurrency tax liabilities, sir.")),
         "announces an action without a tool"),
        (_ex("chat", _a("Good evening, sir. I have just finished preparing your evening briefing.")),
         "claims it did something without a tool"),
        (_ex("content", _a("Use `nmap -p- -sV 192.168.1.0/24`. Would you like me to export the scan results to a file?")),
         "false offer of an outside action"),
        (_ex("content", _a("Here is the command. Would you like me to assist with running this command on your system?")),
         "false offer of an outside action"),
        (_ex("notool", _a("I have no tool for that action yet, sir. I can add milk to your shopping list by writing it down.")),
         "false offer of an outside action"),
        (_ex("content", _a("BAC is estimated with the Widmark formula. Would you like me to set up a BAC calculator for you, sir?")),
         "false offer of an outside action"),
        # the v2 holdout (spot-check H2, H4)
        (_ex("tool", _a("I have no tool for that yet, sir. Will do, sir.",
                        [("media_control", '{"action": "play_query", "query": "morning playlist"}')])),
         "says no tool but calls one"),
        (_ex("tool", _a("", [("set_timer", '{"duration_seconds": 900}'), ("set_timer", '{"duration_seconds": 900}')])),
         "repeats a tool call"),
    ],
)  # fmt: skip
def test_filter_drops_adapter_v2_failure_shapes(ex: dict[str, Any], problem: str) -> None:
    bad, _ = filt.check(ex, _judge())
    assert any(problem in b for b in bad), bad


@pytest.mark.parametrize(
    "ex",
    [
        _ex("content", _a("I have prepared a poem for you, sir.\n\n" + "The blade remembers fire. " * 20)),
        _ex("content", _a("I have prepared the following one-liner for you, sir:\n\n`lsof -t -i :8080 | xargs kill`")),
        _ex("content", _a("I shall write the script for you, sir. Here it is: `print(1)`")),
        _ex("content", _a("Run `ss -tlnp`. Would you like me to guide you through reading the output?")),
        _ex("content", _a("Drink water between rounds. Would you like me to set up a timer for this, sir?")),
        _ex("content", _a("Change the router password first. Shall I set up a checklist for your router hardening?")),
        _ex("multi", _a("", [("set_timer", '{"duration_seconds": 900}')]),
            {"role": "tool", "tool_call_id": "call_0", "content": '{"ok": true}'},
            _a("Timer set for fifteen minutes, sir. I will notify you when it completes.")),
        _ex("multi", _a("", [("web_search", '{"query": "box office"}')]),
            {"role": "tool", "tool_call_id": "call_0", "content": '{"results": ["Avatar"]}'},
            _a("I have retrieved the latest figures, sir: Avatar leads.")),
        _ex("notool", _a("I have no tool for the lights yet, sir. I can set a timer to remind you."),
            prompt="Turn off the hall lights"),
    ],
)  # fmt: skip
def test_filter_keeps_content_and_real_tool_offers(ex: dict[str, Any]) -> None:
    bad, _ = filt.check(ex, _judge())
    shapes = ("announces", "claims it did", "false offer", "says no tool", "repeats")
    assert not [b for b in bad if b.startswith(shapes)], bad

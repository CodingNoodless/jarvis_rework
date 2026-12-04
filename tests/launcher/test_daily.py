"""The daily-use report (D61) from fake logs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from launcher.daily import write_report

DAY = date(2026, 12, 4)


def turn(user: str, reply: str, *, tools: bool = False, **kw: object) -> dict[str, object]:
    calls = [{"name": "get_time", "arguments": {}}] if tools else []
    return {"kind": "turn", "v": 1, "at": "2026-12-04T09:15:00-08:00", "user": user,
            "request_id": f"r{len(user)}",
            "reply": reply, "route": "fast", "category": None, "tool_calls": calls,
            "cancelled": False, "dropped": [], "retried": None, **kw}  # fmt: skip


def write(p: Path, rows: list[dict[str, object]]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_report_counts_and_flags(tmp_path: Path) -> None:
    write(tmp_path / "conversations" / "conversation-20261204.jsonl", [
        turn("What time is it?", "It is 09:15, sir.", tools=True),
        turn("Close the session.", "Very good, sir. I have closed the session."),
        turn("Turn off the lights.", "You're welcome, sir."),
        turn("Tell me a joke.", "A short one, sir: ..."),
        {"kind": "flag", "v": 1, "at": "2026-12-04T09:16:00-08:00", "request_id": "f1",
         "target": "r16", "reason": "wrong time zone", "user": "What time is it?",
         "reply": "It is 09:15, sir."},
    ])  # fmt: skip
    ids = ["r16", "r18", "r20"]  # the first three turns' request IDs (by prompt length)
    write(tmp_path / "logs" / "voice-20261204.jsonl", [
        {"kind": "span", "name": "gate", "dur_ms": d, "request_id": i}
        for d, i in zip((600.0, 700.0, 900.0), ids, strict=True)
    ] + [
        {"kind": "span", "name": "gate", "dur_ms": 5000.0, "request_id": "selftest"},
        {"kind": "span", "name": "consult", "cost_usd": 0.0014, "request_id": "r16"},
        {"kind": "span", "name": "consult", "cost_usd": 1.0, "request_id": "selftest"},
    ])  # fmt: skip
    (tmp_path / "logs" / "launcher-20261204.log").write_text(
        "2026-12-04 08:00:00  START    voice loop on 'glasses'\n"
        "2026-12-04 12:00:00  RESUME   woke from sleep (3600 s gap)\n"
        "2026-12-04 12:00:00  RESTART  resume from sleep\n"
        "2026-12-04 12:00:01  voice | RESTART is not a tag here\n",
        encoding="utf-8",
    )
    path, line = write_report(tmp_path, DAY)
    assert line == ("Fri 04 Dec: 4 turns · median 700 ms (p90 900) · 1 restarts · 0 errors · "
                    "1 flagged by you · 2 possible false claims")  # fmt: skip
    text = path.read_text(encoding="utf-8")
    assert text.index("## Flagged by you") < text.index("| Turns |")  # flags go first
    assert "wrong time zone" in text
    pool = (tmp_path / "candidates" / "flagged.jsonl").read_text(encoding="utf-8")
    assert pool.count("wrong time zone") == 1
    write_report(tmp_path, DAY)  # re-running doesn't duplicate candidates
    assert (tmp_path / "candidates" / "flagged.jsonl").read_text(encoding="utf-8") == pool
    assert "I have closed the session." in text
    assert "Turn off the lights." in text
    assert "Tell me a joke." not in text
    assert "$0.001" in text


def test_empty_day(tmp_path: Path) -> None:
    _, line = write_report(tmp_path, DAY)
    assert line.startswith("Fri 04 Dec: 0 turns · no timed turns · 0 restarts")

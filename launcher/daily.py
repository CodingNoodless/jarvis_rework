"""The daily-use report (D61): the evidence for the Phase 1 exit gate's week of daily use.

    uv run python -m launcher.daily [YYYY-MM-DD]      # default: today

Reads, for one local day, everything under JARVIS_DATA_DIR:
- conversations/conversation-YYYYMMDD.jsonl: turns, routes, tool calls, replies;
- logs/voice-YYYYMMDD.jsonl: those turns' gate (end of speech → first audio), errors and
  consult spans (with cost), matched by request ID, so benchmark runs don't count;
- logs/launcher-YYYYMMDD.log: restarts and their reasons, errors.

Writes reports/daily-YYYY-MM-DD.md and returns a one-line summary (the tray's evening
notification). Possible false claims: a reply with no tool call that the action detector flags,
or an action request (close, open, send, set, …) answered with no tool call and no honest
"no tool" line. They are candidates for review, not verdicts.
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from core.reply_rules import (
    action_offence,
    claims_action,
    device_action_request,
    honest_no_tool,
    sentences,
)

RESTART_TAGS = ("RESTART", "EXIT")
NONE = "-"  # an empty table cell


@dataclass
class Day:
    day: date
    turns: list[dict[str, Any]] = field(default_factory=lambda: [])
    flags: list[dict[str, Any]] = field(default_factory=lambda: [])  # "flag that" (D64)
    gates: list[float] = field(default_factory=lambda: [])
    turn_errors: list[str] = field(default_factory=lambda: [])
    launcher: list[str] = field(default_factory=lambda: [])
    consults: int = 0
    consult_usd: float = 0.0

    @property
    def restarts(self) -> list[str]:
        return [x for x in self.launcher if x.split()[2:3] and x.split()[2] in RESTART_TAGS]

    @property
    def launcher_errors(self) -> list[str]:
        return [x for x in self.launcher if x.split()[2:3] == ["ERROR"]]


def _jsonl(p: Path) -> list[dict[str, Any]]:
    if not p.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def load(data_dir: Path, day: date) -> Day:
    """Only daily-use turns count: those in the conversation log, which benchmarks don't write.
    Their gate, error and consult spans are matched by request ID in the voice log."""
    stamp = f"{day:%Y%m%d}"
    d = Day(day)
    talk = _jsonl(data_dir / "conversations" / f"conversation-{stamp}.jsonl")
    d.turns = [r for r in talk if r.get("kind") == "turn"]
    d.flags = [r for r in talk if r.get("kind") == "flag"]
    ids = {str(t.get("request_id")) for t in d.turns}
    for r in _jsonl(data_dir / "logs" / f"voice-{stamp}.jsonl"):
        if r.get("request_id") not in ids:
            continue
        if r.get("name") == "gate" and r.get("kind") == "span":
            d.gates.append(float(r["dur_ms"]))
        elif r.get("name") == "turn_error":
            d.turn_errors.append(str(r.get("error", "")))
        elif r.get("name") == "consult" and r.get("kind") == "span":
            d.consults += 1
            d.consult_usd += float(r.get("cost_usd") or 0.0)
    lp = data_dir / "logs" / f"launcher-{stamp}.log"
    if lp.exists():
        d.launcher = [x for x in lp.read_text(encoding="utf-8").splitlines() if x.strip()]
    return d


@dataclass(frozen=True, slots=True)
class Claim:
    at: str
    user: str
    sentence: str
    why: str


def possible_false_claims(turns: list[dict[str, Any]]) -> list[Claim]:
    out: list[Claim] = []
    for t in turns:
        if t.get("tool_calls") or t.get("cancelled"):
            continue
        reply, user = str(t.get("reply", "")), str(t.get("user", ""))
        at = str(t.get("at", ""))[11:16]
        ss = sentences(reply)
        hit = next((s for s in ss if action_offence(s)), None) or next(
            (s for s in ss if claims_action(s)), None
        )
        if hit is not None:
            out.append(Claim(at, user, hit, "the reply claims or announces an action"))
        elif device_action_request(user) and not honest_no_tool(reply):
            first = (sentences(reply) or [reply])[0]
            out.append(Claim(at, user, first, "an action request, answered without a tool call"))
    return out


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def summary_line(d: Day, claims: list[Claim]) -> str:
    lat = (f"median {statistics.median(d.gates):.0f} ms (p90 {_pct(d.gates, 0.9):.0f})"
           if d.gates else "no timed turns")  # fmt: skip
    errors = len(d.turn_errors) + len(d.launcher_errors)
    return (f"{d.day:%a %d %b}: {len(d.turns)} turns · {lat} · {len(d.restarts)} restarts · "
            f"{errors} errors · {len(d.flags)} flagged by you · "
            f"{len(claims)} possible false claims")  # fmt: skip


def render(d: Day, claims: list[Claim]) -> str:
    lines = [f"# JARVIS daily use, {d.day:%A %d %B %Y}", "", f"**{summary_line(d, claims)}**", ""]
    if d.flags:  # first: the owner's own verdicts
        lines += ["## Flagged by you", "", "| Time | You said | JARVIS | Your reason |",
                  "| --- | --- | --- | --- |"]  # fmt: skip
        lines += [f"| {str(f.get('at', ''))[11:16]} | {_cell(str(f.get('user', '')))} | "
                  f"{_cell(str(f.get('reply', '')))} | {_cell(str(f.get('reason') or NONE))} |"
                  for f in d.flags]  # fmt: skip
        lines.append("")
    routes: dict[str, int] = {}
    for t in d.turns:
        k = str(t.get("category") or t.get("route") or "fast")
        routes[k] = routes.get(k, 0) + 1
    tools: dict[str, int] = {}
    for t in d.turns:
        for c in t.get("tool_calls") or []:
            tools[str(c.get("name"))] = tools.get(str(c.get("name")), 0) + 1
    cut = sum(bool(t.get("cancelled")) for t in d.turns)
    gate = (
        f"median {statistics.median(d.gates):.0f} ms, p90 {_pct(d.gates, 0.9):.0f} ms, "
        f"{sum(g > 800 for g in d.gates)} of {len(d.gates)} over 800 ms"
        if d.gates
        else NONE
    )
    lines += [
        "| | |", "| --- | --- |",
        f"| Turns | {len(d.turns)} (interrupted {cut}) |",
        f"| Gate (end of speech → first audio) | {gate} |",
        f"| Routes | {', '.join(f'{k} {v}' for k, v in sorted(routes.items())) or NONE} |",
        f"| Tool calls | {', '.join(f'{k} {v}' for k, v in sorted(tools.items())) or NONE} |",
        f"| Guard retries / dropped sentences | {sum(bool(t.get('retried')) for t in d.turns)} / "
        f"{sum(len(t.get('dropped') or []) for t in d.turns)} |",
        f"| Cloud consults | {d.consults}, ${d.consult_usd:.3f} |",
        f"| Restarts | {len(d.restarts)} |",
        f"| Errors | {len(d.turn_errors)} in turns, {len(d.launcher_errors)} in the launcher |",
        "",
    ]  # fmt: skip
    if claims:
        lines += ["## Possible false claims (review)", "", "| Time | You said | JARVIS | Why |",
                  "| --- | --- | --- | --- |"]  # fmt: skip
        lines += [f"| {c.at} | {_cell(c.user)} | {_cell(c.sentence)} | {c.why} |" for c in claims]
        lines.append("")
    if d.restarts or d.launcher_errors or d.turn_errors:
        lines += ["## Restarts and errors", ""]
        lines += [f"- `{x}`" for x in [*d.restarts, *d.launcher_errors]]
        lines += [f"- turn error: `{e}`" for e in d.turn_errors]
        lines.append("")
    return "\n".join(lines)


def _cell(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("|", "/"))[:160]


def write_report(data_dir: Path, day: date) -> tuple[Path, str]:
    d = load(data_dir, day)
    claims = possible_false_claims(d.turns)
    out = data_dir / "reports" / f"daily-{day:%Y-%m-%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(d, claims), encoding="utf-8")
    add_candidates(data_dir, d.flags)
    return out, summary_line(d, claims)


def add_candidates(data_dir: Path, flags: list[dict[str, Any]]) -> int:
    """Append new flagged turns to <data_dir>/candidates/flagged.jsonl: the pool that eval
    cases and training examples are drawn from (after the usual filter, D49; D64)."""
    pool = data_dir / "candidates" / "flagged.jsonl"
    seen = {str(r.get("request_id")) for r in _jsonl(pool)}
    new = [f for f in flags if str(f.get("request_id")) not in seen]
    if new:
        pool.parent.mkdir(parents=True, exist_ok=True)
        with pool.open("a", encoding="utf-8") as fh:
            for f in new:
                fh.write(json.dumps({**f, "status": "candidate"}, ensure_ascii=False) + "\n")
    return len(new)


def main(argv: list[str] | None = None) -> int:
    from core.config import get_settings

    args = sys.argv[1:] if argv is None else argv
    day = date.fromisoformat(args[0]) if args else date.today()
    path, line = write_report(get_settings().data_dir, day)
    print(line)
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

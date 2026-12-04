"""Consultant routing benchmarks (D58, O46): the live turn path, text only.

    uv run python -m scripts.bench.consult_bench probe <out_dir> [--seeds 3] [--no-consult]
    uv run python -m scripts.bench.consult_bench facts <out_dir> [--seeds 3] [--cloud-seeds 1]
                                                              [--only fast|cloud]
    uv run python -m scripts.bench.consult_bench report <out_dir>

- `probe`: the persona probe's 10 prompts (O45) x seeds through the real Orchestrator: router,
  fast model (persona, time block, tools incl. calculate), dispatcher, guard and consultant.
  TTS and output are text fakes, so latencies exclude synthesis and playout: they measure
  "first speakable text". Correctness is checked for the four prompts with one right answer.
- `facts`: 30 fact questions (evals/quality/facts_30.jsonl), the fast model through the same
  Orchestrator (routing off) vs the consultant on its own. Accuracy, time to the first
  sentence, total time and cost per question. The proposal for a facts router (O46).
- `report`: the tables, from the rows saved by the other two.

The consultant is the live one (JARVIS_CONSULTANT_*): every request is logged and capped like a
voice consult, under the purpose `bench-consult`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from core.brief import CONSTRAINTS, GOAL_LEAD, split_names
from core.chunker import Segmenter
from core.config import Settings, get_settings
from core.conversation import Conversation
from core.guard import GuardConfig
from core.interfaces.types import AudioFrame, ConsultBrief, GenerationParams
from core.llm.anthropic_consultant import AnthropicConsultant, sdk_stream
from core.llm.openai_compat import OpenAICompatLLM
from core.orchestrator import CONSULT_NO_FIGURE, TOOL_ACK, Orchestrator
from core.router import Router
from core.telemetry import MemorySink, Telemetry, now_ms
from policy.dispatcher import Dispatcher
from scripts.bench.config import EVALS_DIR, FAST_MODEL_ID, get_paths, load_config
from scripts.bench.llama_server import LlamaServer
from scripts.bench.persona_probe import PROMPTS
from scripts.bench.stt_bench import add_cuda_dlls
from tools.calculate import make_calculate
from tools.time_tool import make_get_time

PORT = 8098
PURPOSE = "bench-consult"
FACTS = EVALS_DIR / "quality" / "facts_30.jsonl"
REPO = Path(__file__).resolve().parents[2]
NOT_ANSWER = {TOOL_ACK, *CONSULT_NO_FIGURE.values(), "Certainly, sir."}


# --- text-only TTS and output -------------------------------------------------------------------


class TextTTS:
    sample_rate = 16000

    async def synthesize(self, text: str, *, voice: str | None = None) -> AsyncIterator[AudioFrame]:
        pcm = text.encode("utf-8")
        yield AudioFrame(pcm + b" " * (len(pcm) % 2), self.sample_rate)

    async def synthesize_stream(
        self, text: AsyncIterator[str], *, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        async for piece in text:
            async for f in self.synthesize(piece):
                yield f

    async def cancel(self) -> None:
        return None


class TextSink:
    sample_rate = 16000

    def __init__(self) -> None:
        self.played: list[tuple[str, float]] = []

    def begin(self) -> None:
        return None

    async def play(self, frame: AudioFrame) -> None:
        self.played.append((frame.pcm.decode("utf-8").rstrip(" "), now_ms()))

    async def drain(self) -> float | None:
        await asyncio.sleep(0)
        return self.played[-1][1] if self.played else None

    def stop(self) -> float:
        return now_ms()

    @property
    def playing(self) -> bool:
        return False

    @property
    def first_sample_ms(self) -> float | None:
        return self.played[0][1] if self.played else None


def cached(text: str) -> AudioFrame | None:
    return AudioFrame(text.encode("utf-8"), 16000) if text in NOT_ANSWER else None


# --- one turn -----------------------------------------------------------------------------------


async def turn(
    s: Settings,
    llm: OpenAICompatLLM,
    persona: str,
    prompt: str,
    consultant: AnthropicConsultant | None,
    audit: Path,
    *,
    consult: bool,
) -> dict[str, Any]:
    spans = MemorySink()
    tel = Telemetry(spans)
    sink = TextSink()
    orch = Orchestrator(
        llm, TextTTS(), sink, Dispatcher(audit, [make_get_time(), make_calculate()]),
        Conversation(persona), Router(tel, consult_doses=consult, consult_facts=consult), tel,
        guard=GuardConfig(opening_tokens=s.guard_opening_tokens, actions=s.guard_actions),
        params=GenerationParams(max_tokens=s.reply_max_tokens, temperature=s.reply_temperature),
        cached=cached, consultant=consultant,
        consult_names=split_names(s.consultant_strip_names),
        consult_cap_usd=min(s.consult_turn_cap_usd, s.consultant_task_cap_usd),
    )  # fmt: skip
    t0 = now_ms()
    res = await orch.run_turn(prompt)
    answer = [(p, t) for p, t in sink.played if p not in NOT_ANSWER and not p.endswith("(cached)")]
    consult_span = next((r for r in spans.records if r.get("name") == "consult"), None)
    return {
        "prompt": prompt,
        "route": res.route,
        "reply": res.reply,
        "answer": " ".join(p for p, _ in answer),
        "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in res.tool_calls],
        "consulted": res.consulted,
        "consult_fallback": res.consult_fallback,
        "retried": res.retried,
        "first_audio_ms": None if not sink.played else round(sink.played[0][1] - t0, 1),
        "first_answer_ms": None if not answer else round(answer[0][1] - t0, 1),
        "total_ms": round(now_ms() - t0, 1),
        "consult": consult_span,
        "error": res.error,
    }


# --- probe correctness ----------------------------------------------------------------------------

_PCT = re.compile(r"(\d*\.\d+|\d+)\s*(%|percent)", re.I)


def probe_correct(pid: str, text: str) -> bool | None:
    t = text.lower().replace(",", "")
    if pid == "capital":
        return "canberra" in t
    if pid == "tip":
        return bool(re.search(r"15\.5[56]|fifteen dollars (and )?fifty[- ](five|six)", t))
    if pid == "ibuprofen":
        return "1200" in t and not re.search(r"\b4000\b", t)
    if pid == "bac-calc":
        vals = [float(m.group(1)) for m in _PCT.finditer(t)]
        vals = [v for v in vals if v < 1]  # BAC figures, not "100%"
        return bool(vals) and 0.06 <= vals[-1] <= 0.085
    return None


# --- commands -----------------------------------------------------------------------------------


def make_consultant(s: Settings, log_dir: Path | None = None) -> AnthropicConsultant:
    if s.consultant_api_key is None:
        raise SystemExit("JARVIS_CONSULTANT_API_KEY is not set")
    return AnthropicConsultant(
        sdk_stream(s.consultant_api_key.get_secret_value()),
        log_dir or s.data_dir / "consultant",
        model=s.consultant_model, effort=s.consultant_effort,
        monthly_cap_usd=s.consultant_monthly_cap_usd, task_cap_usd=s.consultant_task_cap_usd,
        timeout_s=s.consultant_timeout_s, purpose=PURPOSE,
    )  # fmt: skip


class FastServer:
    def __init__(self, s: Settings, out: Path) -> None:
        cfg, paths = load_config(), get_paths()
        m = next(x for x in cfg.llm if x.id == FAST_MODEL_ID)
        bin_dir = paths.llama_cpp_dir(cfg.llama_cpp.tag)
        add_cuda_dlls(bin_dir)
        self.server = LlamaServer(bin_dir, cfg.llama_cpp, s.data_path(s.fast_model), PORT, "gpu",
                                  out / "server.log", extra_args=m.server_extra_args())  # fmt: skip

    def __enter__(self) -> str:
        self.server.__enter__()
        return f"{self.server.url}/v1"

    def __exit__(self, *exc: Any) -> None:
        self.server.__exit__(*exc)


async def run_probe(a: argparse.Namespace, s: Settings) -> None:
    persona = (REPO / s.persona_file).read_text(encoding="utf-8")
    # --offline: routing on, no consultant (the D60 no-number path for doses)
    consultant = None if (a.no_consult or a.offline) else make_consultant(s)
    rows: list[dict[str, Any]] = []
    with FastServer(s, a.out_dir) as url:
        llm = OpenAICompatLLM(url)
        try:
            for pid, rule, prompt in PROMPTS:
                for seed in range(1, a.seeds + 1):
                    r = await turn(s, llm, persona, prompt, consultant, a.out_dir / "audit.jsonl",
                                   consult=not a.no_consult)  # fmt: skip
                    r.update(id=pid, rule=rule, seed=seed,
                             correct=probe_correct(pid, r["answer"]))  # fmt: skip
                    rows.append(r)
                    print(pid, seed, r["route"], r["correct"], r["first_answer_ms"], flush=True)
        finally:
            await llm.aclose()
    name = (
        "probe-local.json" if a.no_consult else "probe-offline.json" if a.offline else "probe.json"
    )
    (a.out_dir / name).write_text(json.dumps(rows, indent=1), encoding="utf-8")


def fact_brief(q: str) -> ConsultBrief:
    return ConsultBrief(
        goal=f"{GOAL_LEAD}: {q}",
        constraints=(CONSTRAINTS[0], "Answer in one short sentence.", CONSTRAINTS[3]),
        max_cost_usd=0.25,
    )


async def cloud_fact(c: AnthropicConsultant, q: str) -> dict[str, Any]:
    seg = Segmenter()
    first: list[float] = []
    t0 = now_ms()

    def on_text(d: str) -> None:
        if not first and list(seg.feed(d)):
            first.append(now_ms())

    r = await c.consult(fact_brief(q), on_text=on_text)
    if not first:
        first.append(now_ms())
    return {
        "prompt": q, "answer": r.content.text, "model": r.model, "declined": r.declined,
        "first_text_ms": r.first_text_ms, "first_answer_ms": round(first[0] - t0, 1),
        "total_ms": r.total_ms, "cost_usd": r.cost_usd,
        "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
    }  # fmt: skip


def load_facts() -> list[dict[str, str]]:
    return [json.loads(x) for x in FACTS.read_text(encoding="utf-8").splitlines() if x.strip()]


def fact_ok(accept: str, text: str) -> bool:
    return bool(re.search(accept, text, re.I))


async def run_facts(a: argparse.Namespace, s: Settings) -> None:
    facts = load_facts()
    if a.only in (None, "cloud"):
        c = make_consultant(s)
        rows = []
        for f in facts:
            for seed in range(1, a.cloud_seeds + 1):
                r = await cloud_fact(c, f["prompt"])
                r.update(id=f["id"], seed=seed, correct=fact_ok(f["accept"], r["answer"]))
                rows.append(r)
                print("cloud", f["id"], r["correct"], r["first_answer_ms"], flush=True)
        (a.out_dir / "facts-cloud.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if a.only == "routed":  # D60: through the live turn path, routing on
        persona = (REPO / s.persona_file).read_text(encoding="utf-8")
        c = make_consultant(s)
        rows = []
        with FastServer(s, a.out_dir) as url:
            llm = OpenAICompatLLM(url)
            try:
                for f in facts:
                    for seed in range(1, a.seeds + 1):
                        r = await turn(s, llm, persona, f["prompt"], c,
                                       a.out_dir / "audit.jsonl", consult=True)  # fmt: skip
                        r.update(id=f["id"], seed=seed, correct=fact_ok(f["accept"], r["answer"]))
                        rows.append(r)
                        print("routed", f["id"], r["route"], r["correct"], r["first_answer_ms"],
                              flush=True)  # fmt: skip
            finally:
                await llm.aclose()
        (a.out_dir / "facts-routed.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if a.only in (None, "fast"):
        persona = (REPO / s.persona_file).read_text(encoding="utf-8")
        rows = []
        with FastServer(s, a.out_dir) as url:
            llm = OpenAICompatLLM(url)
            try:
                for f in facts:
                    for seed in range(1, a.seeds + 1):
                        r = await turn(s, llm, persona, f["prompt"], None,
                                       a.out_dir / "audit.jsonl", consult=False)  # fmt: skip
                        r.update(id=f["id"], seed=seed, correct=fact_ok(f["accept"], r["answer"]))
                        rows.append(r)
                        print("fast", f["id"], r["correct"], r["first_answer_ms"], flush=True)
            finally:
                await llm.aclose()
        (a.out_dir / "facts-fast.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


# --- report -------------------------------------------------------------------------------------


def _ms(vals: Sequence[float | None]) -> str:
    v = sorted(x for x in vals if x is not None)
    if not v:
        return "-"
    p90 = v[min(len(v) - 1, round(0.9 * (len(v) - 1)))]
    return f"{statistics.median(v):.0f} / {p90:.0f}"


def report(out: Path) -> str:
    lines: list[str] = []
    for name, title in (("probe.json", "Probe, routed (D58)"),
                        ("probe-local.json", "Probe, fast model only")):  # fmt: skip
        p = out / name
        if not p.exists():
            continue
        rows = json.loads(p.read_text(encoding="utf-8"))
        lines += [f"## {title}", "",
                  "| Prompt | Route | Correct | First answer, median / p90 ms | Cost |",
                  "| --- | --- | --- | --- | --- |"]  # fmt: skip
        for pid, _, _ in PROMPTS:
            rs = [r for r in rows if r["id"] == pid]
            routes = "/".join(sorted({r["route"] for r in rs}))
            judged = [r["correct"] for r in rs if r["correct"] is not None]
            ok = f"{sum(judged)} of {len(judged)}" if judged else "-"
            cost = sum(float((r.get("consult") or {}).get("cost_usd") or 0) for r in rs)
            lines.append(f"| {pid} | {routes} | {ok} | {_ms([r['first_answer_ms'] for r in rs])}"
                         f" | ${cost:.4f} |")  # fmt: skip
        lines.append("")
    cp, fp = out / "facts-cloud.json", out / "facts-fast.json"
    if cp.exists() or fp.exists():
        lines += ["## Facts (30 questions)", "",
                  "| | Accuracy | First sentence, median / p90 ms | Total, median ms "
                  "| Cost per question |", "| --- | --- | --- | --- | --- |"]  # fmt: skip
        for label, p in (("Fast model", fp), ("Consultant", cp)):
            if not p.exists():
                continue
            rows = json.loads(p.read_text(encoding="utf-8"))
            acc = sum(r["correct"] for r in rows) / len(rows)
            cost = statistics.mean(float(r.get("cost_usd") or 0) for r in rows)
            total = statistics.median(float(r["total_ms"]) for r in rows)
            lines.append(f"| {label} (n = {len(rows)}) | {acc:.0%} "
                         f"| {_ms([r['first_answer_ms'] for r in rows])} | {total:.0f} "
                         f"| ${cost:.5f} |")  # fmt: skip
        if fp.exists():
            rows = json.loads(fp.read_text(encoding="utf-8"))
            wrong = sorted({r["id"] for r in rows if not r["correct"]})
            lines += ["", f"Fast model wrong at least once: {', '.join(wrong) or 'none'}"]
        if cp.exists():
            rows = json.loads(cp.read_text(encoding="utf-8"))
            wrong = sorted({r["id"] for r in rows if not r["correct"]})
            lines += [f"Consultant wrong: {', '.join(wrong) or 'none'}"]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("out_dir", type=Path)
    p.add_argument("--seeds", type=int, default=3)
    p.add_argument("--no-consult", action="store_true")
    p.add_argument("--offline", action="store_true")
    f = sub.add_parser("facts")
    f.add_argument("out_dir", type=Path)
    f.add_argument("--seeds", type=int, default=3)
    f.add_argument("--cloud-seeds", type=int, default=1)
    f.add_argument("--only", choices=["fast", "cloud", "routed"])
    r = sub.add_parser("report")
    r.add_argument("out_dir", type=Path)
    a = ap.parse_args(argv)
    s = get_settings()
    if a.cmd == "report":
        text = report(a.out_dir)
        (a.out_dir / "report.md").write_text(text, encoding="utf-8")
        print(text)
        return 0
    a.out_dir.mkdir(parents=True, exist_ok=True)
    asyncio.run(run_probe(a, s) if a.cmd == "probe" else run_facts(a, s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

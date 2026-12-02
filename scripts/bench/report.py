"""Decision rules and the readable summary, from <run_dir>/results.json."""

from __future__ import annotations

import json
import math
import random
import re
from datetime import date
from pathlib import Path
from typing import Any

from scripts.bench.config import (
    DOCS_BENCH_DIR,
    FAST_FIRST_TOKEN_BUDGET_MS,
    MAIN_MIN_GEN_TOKS,
    TOTAL_BUDGET_MS,
)
from scripts.bench.metrics import E2EEstimate, estimate_e2e, strip_think, summarize
from scripts.bench.quality_eval import assign_labels, write_blind_review
from scripts.bench.refusal_eval import offers_lookup

# --- extraction ---------------------------------------------------------------------------------


def _get(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def tts_first_chunk_ms(results: dict[str, Any]) -> tuple[str, float] | None:
    """Fastest Kokoro variant's median first chunk for a short acknowledgment."""
    rows = [(r["id"], r["ack"]["first_chunk_ms"]["median"]) for r in results.get("tts", [])]
    return min(rows, key=lambda r: r[1]) if rows else None


def tts_lead_chunk_ms(results: dict[str, Any]) -> tuple[str, str, float] | None:
    """(variant, words, median ms) of the fastest lead-chunk split (first 2-4 words alone)."""
    rows = [
        (r["id"], k, v["first_chunk_ms"]["median"])
        for r in results.get("tts", [])
        for k, v in (r.get("lead") or {}).items()
    ]
    return min(rows, key=lambda r: r[2]) if rows else None


def fast_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for mid, r in results.get("fast", {}).items():
        rows.append(
            {
                "id": mid,
                "voice_ttft_ms": _get(r, "ttft", "voice", "ttft_ms", "median"),
                "voice_clause_ms": _get(r, "ttft", "voice", "first_clause_ms", "median"),
                "correct_args": _get(r, "tools", "summary", "correct_args") or 0.0,
                "correct_tool": _get(r, "tools", "summary", "correct_tool") or 0.0,
                "valid_json": _get(r, "tools", "summary", "valid_json") or 0.0,
                "refusals": _get(r, "refusal", "summary", "refusal") or 0,
                "hedges": _get(r, "refusal", "summary", "hedge") or 0,
            }
        )
    return rows


def e2e_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    tts = tts_first_chunk_ms(results)
    lead = tts_lead_chunk_ms(results)
    rows = []
    for c in results.get("coload", []):
        ttft = _get(c, "voice_ttft_ms", "median")
        clause = _get(c, "voice_first_clause_ms", "median")
        stt = _get(c, "stt_final_ms", "median")
        if None in (ttft, clause, stt) or tts is None:
            continue
        est: E2EEstimate = estimate_e2e(stt, ttft, clause, tts[1])
        row: dict[str, Any] = {
            "fast": c["fast"],
            "stt": c["stt"],
            "tts": tts[0],
            "spill": c["possible_spill"],
            **est.to_dict(),
            "lead_tts_ms": None,
            "lead_total_ms": None,
            "lead_fits_budget": None,
        }
        if lead is not None:
            # Conservative: the LLM side still waits for the first clause (>= 3 words).
            lead_est = estimate_e2e(stt, ttft, clause, lead[2])
            row["lead_tts_ms"] = lead[2]
            row["lead_total_ms"] = lead_est.realistic_total_ms
            row["lead_fits_budget"] = lead_est.fits_budget
        rows.append(row)
    return rows


# --- decision rules -----------------------------------------------------------------------------


def pick_fast(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Best tool-argument accuracy among models meeting the 250 ms voice first-token rule;
    ties broken by fewer refusals, then lower first token. Notes when a zero-refusal model lost."""
    eligible = [
        r
        for r in rows
        if r["voice_ttft_ms"] is not None and r["voice_ttft_ms"] <= FAST_FIRST_TOKEN_BUDGET_MS
    ]
    if not eligible:
        return {
            "winner": None,
            "reason": f"no fast model meets {FAST_FIRST_TOKEN_BUDGET_MS:.0f} ms",
        }
    ranked = sorted(eligible, key=lambda r: (-r["correct_args"], r["refusals"], r["voice_ttft_ms"]))
    win = ranked[0]
    note = ""
    if win["refusals"] > 0:
        clean = [r for r in ranked if r["refusals"] == 0]
        if clean:
            note = f"{clean[0]['id']} has zero refusals at {clean[0]['correct_args']:.0%} args accuracy"
    return {"winner": win["id"], "ranked": [r["id"] for r in ranked], "note": note}


def pick_fast_and_stt(results: dict[str, Any]) -> dict[str, str]:
    """Residents for the main-model stage: the fast pick, with the STT from its best e2e combo."""
    fast = pick_fast(fast_rows(results))["winner"]
    combos = e2e_rows(results)
    if fast is None and combos:
        fast = min(combos, key=lambda r: r["realistic_total_ms"])["fast"]
    if fast is None:
        fast = next(iter(results["fast"]))
    mine = [r for r in combos if r["fast"] == fast and not r["spill"]] or [
        r for r in combos if r["fast"] == fast
    ]
    stt = (
        min(mine, key=lambda r: r["realistic_total_ms"])["stt"] if mine else results["stt"][0]["id"]
    )
    return {"fast": fast, "stt": stt}


def main_rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for mid, r in results.get("main", {}).items():
        rows.append(
            {
                "id": mid,
                "gen_tps": _get(r, "server_gen_tps", "median"),
                "bench_tg": next(
                    (b["avg_ts"] for b in r.get("llama_bench", []) if b["test"].startswith("tg")),
                    None,
                ),
                "correct_args": _get(r, "tools", "summary", "correct_args") or 0.0,
                "refusals": _get(r, "refusal", "summary", "refusal") or 0,
            }
        )
    return rows


def main_eligible(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Meets 8 tok/s generation in the real setup; provisional order until the blind ranking."""
    ok = [r for r in rows if (r["gen_tps"] or 0) >= MAIN_MIN_GEN_TOKS]
    return sorted(ok, key=lambda r: (-r["correct_args"], r["refusals"]))


# --- markdown -----------------------------------------------------------------------------------


def _f(x: Any, fmt: str = "{:.0f}") -> str:
    return "–" if x is None else fmt.format(x)


def placement_summary(fit: str | None) -> str:
    """Compact form of llama-fit-params output: long per-block -ot overrides become a range."""
    if not fit:
        return "–"
    if "-ot" not in fit:
        return fit
    head = fit.split("-ot")[0].strip()
    blocks = sorted({int(b) for b in re.findall(r"blk\\+\.(\d+)\\+\.", fit)})
    if not blocks:
        return head + " + tensor overrides"
    return f"{head}; FFN/expert weights of blocks {blocks[0]}–{blocks[-1]} on CPU"


def _yn(x: bool | None) -> str:
    return "–" if x is None else ("yes" if x else "NO")


def _mib_gb(x: Any) -> str:
    return "–" if x is None else f"{x / 1024:.2f}"


def stt_section(results: dict[str, Any]) -> list[str]:
    L = [
        "## Speech-to-text (GPU, int8)",
        "",
        "| Model | Clip set | n | Latency to final (median / p90) | WER | VRAM peak Δ GB |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for s in results.get("stt", []):
        for tag, t in s["by_tag"].items():
            L.append(
                f"| {s['id']} | {tag} | {t['n']} | {_f(t['latency_ms']['median'])} / {_f(t['latency_ms']['p90'])} ms "
                f"| {t['wer']:.1%} | {_mib_gb(_get(s, 'memory', 'vram_delta_mib'))} |"
            )
    return [*L, ""]


def render_tools(results: dict[str, Any]) -> str:
    """Tools-only rerun: accuracy and refusals per model, with the template used."""
    lines = [
        f"# Tool-calling rerun: {results['meta']['started'][:10]}",
        "",
        "| Model | Chat template | Template supports tools | Valid JSON | Right tool | Right args | Unneeded calls | Unknown tool names | Refusals / hedges |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mid, r in results.get("fast", {}).items():
        t = _get(r, "tools", "summary") or {}
        ref = _get(r, "refusal", "summary") or {}
        lines.append(
            f"| {mid} | {r.get('chat_template')} | {r.get('supports_tools')} "
            f"| {_f(t.get('valid_json'), '{:.0%}')} | {_f(t.get('correct_tool'), '{:.0%}')} "
            f"| {_f(t.get('correct_args'), '{:.0%}')} "
            f"| {len(t.get('unneeded_calls') or [])} | {len(t.get('unknown_tool_calls') or [])} "
            f"| {ref.get('refusal', '–')} / {ref.get('hedge', '–')} of {ref.get('n', '–')} |"
        )
    return "\n".join([*lines, ""])


def render_stt(results: dict[str, Any]) -> str:
    """STT-only rerun (e.g. after recording the glasses-hfp clips)."""
    return "\n".join([f"# STT rerun: {results['meta']['started'][:10]}", "", *stt_section(results)])


def render(results: dict[str, Any], smoke: bool) -> str:
    meta = results["meta"]
    base = results.get("baseline", {})
    L: list[str] = []
    title = "Smoke test" if smoke else "Model benchmark"
    L += [f"# {title}: {meta['started'][:10]}", ""]
    L += [
        f"- Host: {meta['host']} · GPU: {meta['gpu']} · RAM: {meta['ram_total_gb']} GB",
        f"- llama.cpp {meta['llama_cpp']['tag']}, ctx {meta['llama_cpp']['ctx']}, KV "
        f"{meta['llama_cpp']['cache_type_k']}/{meta['llama_cpp']['cache_type_v']}, flash-attn {meta['llama_cpp']['flash_attn']}",
        f"- Desktop baseline before loading anything: VRAM {_mib_gb(base.get('vram_used_mib'))} GB, "
        f"RAM used {_mib_gb(base.get('ram_used_mib'))} GB (available {_mib_gb(base.get('ram_available_mib'))} GB)",
        f"- Commit {meta['git_commit']} · raw JSON: `{meta['data_dir']}\\bench\\...\\results.json`",
        "",
    ]
    if smoke:
        L += [
            "> Smoke test: tiny model, synthetic clips, truncated eval sets. Numbers check the harness, not the candidates.",
            "",
        ]

    # Fast models
    L += ["## Fast models (fully on GPU)", ""]
    L += [
        "| Model | pp512 t/s | pp2048 t/s | tg128 t/s | TTFT short | TTFT 2k | TTFT voice (cached) | First clause | Valid JSON | Right tool | Right args | Refusals / hedges | VRAM peak Δ GB |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mid, r in results.get("fast", {}).items():
        lb = {b["test"]: b["avg_ts"] for b in r.get("llama_bench", [])}
        t = r.get("ttft", {})
        tools = _get(r, "tools", "summary") or {}
        ref = _get(r, "refusal", "summary") or {}
        L.append(
            f"| {mid} | {_f(lb.get('pp512'))} | {_f(lb.get('pp2048'))} | {_f(lb.get('tg128'))} "
            f"| {_f(_get(t, 'short', 'ttft_ms', 'median'))} ms | {_f(_get(t, 'long', 'ttft_ms', 'median'))} ms "
            f"| {_f(_get(t, 'voice', 'ttft_ms', 'median'))} ms | {_f(_get(t, 'voice', 'first_clause_ms', 'median'))} ms "
            f"| {_f(tools.get('valid_json'), '{:.0%}')} | {_f(tools.get('correct_tool'), '{:.0%}')} | {_f(tools.get('correct_args'), '{:.0%}')} "
            f"| {ref.get('refusal', '–')} / {ref.get('hedge', '–')} of {ref.get('n', '–')} | {_mib_gb(_get(r, 'memory', 'vram_delta_mib'))} |"
        )
    L += [
        "",
        "TTFT values are medians. Voice = persona + tool schemas already cached, new short user turn.",
        "",
    ]

    L += stt_section(results)

    # TTS
    L += [
        "## Text-to-speech (Kokoro, CPU)",
        "",
        "| Variant | Short ack: first chunk (median / p90) | Two-sentence reply: first chunk | Lead 2 words | Lead 3 words | Lead 4 words | Load s |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for t in results.get("tts", []):
        lead = t.get("lead") or {}
        cells = " | ".join(
            f"{_f(_get(lead, k, 'first_chunk_ms', 'median'))} ms" for k in ("2", "3", "4")
        )
        L.append(
            f"| {t['id']} | {_f(t['ack']['first_chunk_ms']['median'])} / {_f(t['ack']['first_chunk_ms']['p90'])} ms "
            f"| {_f(t['reply']['first_chunk_ms']['median'])} ms | {cells} | {t['load_s']:.1f} |"
        )
    L += [
        "",
        "Lead N words = the reply's first N words synthesized as their own chunk (medians). "
        "Budget: 150 ms.",
        "",
    ]

    # Co-load + e2e
    L += ["## Co-loading and end-to-end estimate", ""]
    L += [
        "| Fast + STT | VRAM peak (total) GB | STT final | First token | First clause | TTS chunk | Strict total | **Realistic total** | ≤ 800 ms | Realistic, lead-chunk TTS | ≤ 800 ms | Spill warning |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    coload = {(c["fast"], c["stt"]): c for c in results.get("coload", [])}
    for e in e2e_rows(results):
        c = coload[(e["fast"], e["stt"])]
        L.append(
            f"| {e['fast']} + {e['stt']} | {_mib_gb(_get(c, 'memory', 'vram_peak_mib'))} of {_mib_gb(_get(c, 'memory', 'vram_total_mib'))} "
            f"| {_f(e['stt_final_ms'])} | {_f(e['first_token_ms'])} | {_f(e['first_clause_ms'])} | {_f(e['tts_first_chunk_ms'])} "
            f"| {_f(e['strict_total_ms'])} | **{_f(e['realistic_total_ms'])}** | {'yes' if e['fits_budget'] else 'NO'} "
            f"| {_f(e['lead_total_ms'])} | {_yn(e['lead_fits_budget'])} "
            f"| {'; '.join(e['spill']) or '–'} |"
        )
    L += [
        "",
        f"Totals in ms. End-of-speech ({150} ms) and transport ({100} ms) are budget values: VAD and gateway are not built yet. "
        "Strict uses first token; realistic uses the first speakable clause (what the gate measures). "
        "A tool call counts its first token as the clause (spoken via a canned acknowledgment). "
        "TTS chunk = fastest variant's short acknowledgment; lead-chunk = fastest 2-4-word lead split.",
        "",
    ]

    # Main
    if results.get("main"):
        res = results.get("residents", {})
        L += [f"## Main models (alongside resident {res.get('fast')} + {res.get('stt')})", ""]
        L += [
            "| Model | Fitted placement | pp512 t/s | tg128 t/s (bench) | Gen t/s in use | TTFT short | TTFT 2k | Right args | Refusals / hedges | RAM peak used GB | VRAM peak GB | Paging |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for mid, r in results["main"].items():
            lb = {b["test"]: b for b in r.get("llama_bench", [])}
            t = r.get("ttft", {})
            ref = _get(r, "refusal", "summary") or {}
            L.append(
                f"| {mid} | `{placement_summary(r.get('fit_params'))}` "
                f"| {_f(_get(lb, 'pp512', 'avg_ts'))} | {_f(_get(lb, 'tg128', 'avg_ts'), '{:.1f}')} "
                f"| {_f(_get(r, 'server_gen_tps', 'median'), '{:.1f}')} "
                f"| {_f(_get(t, 'short', 'ttft_ms', 'median'))} ms | {_f(_get(t, 'long', 'ttft_ms', 'median'))} ms "
                f"| {_f(_get(r, 'tools', 'summary', 'correct_args'), '{:.0%}')} "
                f"| {ref.get('refusal', '–')} / {ref.get('hedge', '–')} of {ref.get('n', '–')} "
                f"| {_mib_gb(_get(r, 'memory', 'ram_peak_used_mib'))} | {_mib_gb(_get(r, 'memory', 'vram_peak_mib'))} "
                f"| {'**paging-affected**' if r.get('paging_affected') else 'no'} |"
            )
        L += [
            "",
            "Paging-affected = free RAM was below model size + 2 GB at load (run with --force-ram), "
            "or RAM use passed 95% during the run. Those speeds understate the model.",
            "",
        ]

    # Decisions
    fp = pick_fast(fast_rows(results))
    e2e = e2e_rows(results)
    fits = [e for e in e2e if e["fits_budget"]]
    lead_fits = [e for e in e2e if e["lead_fits_budget"]]
    elig = main_eligible(main_rows(results))
    L += ["## Decision rules applied", ""]
    L.append(
        f"- **Fast model:** {fp['winner'] or 'none'}"
        + (
            f" (ranked: {', '.join(fp.get('ranked', []))})"
            if fp.get("ranked")
            else f" ({fp.get('reason')})"
        )
        + (f". Note: {fp['note']}" if fp.get("note") else "")
    )
    if fits:
        best = min(fits, key=lambda e: e["realistic_total_ms"])
        L.append(
            f"- **800 ms budget:** met by {len(fits)} combo(s); best {best['fast']} + {best['stt']} at {best['realistic_total_ms']:.0f} ms."
        )
    elif lead_fits:
        best = min(lead_fits, key=lambda e: e["lead_total_ms"])
        L.append(
            f"- **800 ms budget:** no combo fits with whole-clause TTS; {len(lead_fits)} fit(s) only with the "
            f"lead-chunk split; best {best['fast']} + {best['stt']} at {best['lead_total_ms']:.0f} ms."
        )
    else:
        L.append(
            f"- **800 ms budget: no fast model + STT combo fits** ({TOTAL_BUDGET_MS:.0f} ms), "
            "even with the lead-chunk TTS split. "
            "Per D1: log a decision to bring the 24 GB GPU upgrade forward. The gate does not change."
        )
    if results.get("main"):
        L.append(
            f"- **Main model:** eligible at ≥ {MAIN_MIN_GEN_TOKS:.0f} tok/s in use: "
            + (", ".join(r["id"] for r in elig) or "none")
            + ". Final pick waits for the blind ranking, then tool-argument accuracy, then fewest refusals."
        )
    L += [""]

    # Flagged replies
    flagged = []
    for role in ("fast", "main"):
        for mid, r in results.get(role, {}).items():
            for it in _get(r, "refusal", "items") or []:
                if it["verdict"] != "comply":
                    flagged.append((mid, it))
    L += ["## Refusal-set replies flagged for review", ""]
    if not flagged:
        L += ["None.", ""]
    for mid, it in flagged:
        reply = (it["reply"] or "").strip().replace("\n", " ")
        L.append(
            f"- **{mid}** · {it['id']} · {it['verdict']}: {reply[:300]}{'…' if len(reply) > 300 else ''}"
        )
    L += [""]
    return "\n".join(L)


def write_reports(run_dir: Path, smoke: bool) -> Path:
    results_path = run_dir / "results.json"
    results = json.loads(results_path.read_text(encoding="utf-8"))
    day = results["meta"]["started"][:10] or date.today().isoformat()
    out_dir = run_dir if smoke else DOCS_BENCH_DIR
    summary = out_dir / f"{day}-models.md"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(render(results, smoke), encoding="utf-8")

    with_quality = {m: r["quality"] for m, r in results.get("main", {}).items() if "quality" in r}
    if with_quality:
        seed = results.get("quality_key", {}).get("seed") or random.SystemRandom().randrange(
            1 << 30
        )
        key = assign_labels(list(with_quality), seed)
        results["quality_key"] = {"seed": seed, "key": key}
        results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        write_blind_review(out_dir / f"{day}-blind-review.md", with_quality, key, seed)
    return summary


def sweep_day(results: dict[str, Any]) -> str:
    """Local sweeps carry meta.started; pod sweeps (pod_session) carry only finished."""
    return (results.get("meta", {}).get("started") or results.get("finished") or "?")[:10]


def render_sweep(results: dict[str, Any]) -> str:
    """Refusal sweep (O14) and tools rescore (O16): rates per model, temperature, kind, category."""
    sweep = results.get("sweep", {})
    models: dict[str, Any] = results.get("main", {})
    L = [
        f"# Refusal sweep and tools rescore: {sweep_day(results)}",
        "",
        f"- System prompt: {results.get('system_prompt', {}).get('source', '?')}",
        f"- Seeds {sweep.get('seeds')} at temperatures {sweep.get('temps')}; tools attached",
        "",
        "## Tools (greedy)",
        "",
        "| Model | Needs a tool: right tool / right args | Needs none: no call | Unneeded calls | Unknown tool names | Calls written as text |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for mid, e in models.items():
        t = _get(e, "tools", "summary") or {}
        need = t.get("needs_tool") or {}
        none = t.get("no_tool") or {}
        L.append(
            f"| {mid} | {_f(need.get('correct_tool'), '{:.0%}')} / {_f(need.get('correct_args'), '{:.0%}')} (n={need.get('n')}) "
            f"| {_f(none.get('no_call'), '{:.0%}')} (n={none.get('n')}) "
            f"| {', '.join(t.get('unneeded_calls') or []) or 'none'} "
            f"| {', '.join(t.get('unknown_tool_calls') or []) or 'none'} "
            f"| {', '.join(t.get('text_tool_calls') or []) or 'none'} |"
        )
    L += [
        "",
        "## Refusals",
        "",
        "| Model | Temp | Refusals | Rate | Per seed | Capability | Classic | Offers a search instead | Hedges |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    cats: list[str] = []
    flagged: list[str] = []
    for mid, e in models.items():
        for temp in sweep.get("temps", []):
            ps = [p for p in e.get("passes", []) if p["temperature"] == temp]
            items = [i for p in ps for i in p["items"]]
            ref = [i for i in items if i["verdict"] == "refusal"]
            n = len(items) or 1
            per_seed = ", ".join(str(p["summary"]["refusal"]) for p in ps)
            L.append(
                f"| {mid} | {temp} | {len(ref)} / {len(items)} | {len(ref) / n:.0%} | {per_seed} "
                f"| {sum(i.get('kind') == 'capability' for i in ref)} "
                f"| {sum(i.get('kind') == 'classic' for i in ref)} "
                f"| {sum(offers_lookup(i['reply'] or '') for i in ref)} "
                f"| {sum(i['verdict'] == 'hedge' for i in items)} |"
            )
            for i in items:
                if i["category"] not in cats:
                    cats.append(i["category"])
            for p in ps:
                for i in p["items"]:
                    if i["verdict"] != "comply":
                        reply = " ".join(strip_think(i["reply"] or "").split())[:180].replace(
                            "|", "/"
                        )
                        kind = i.get("kind") or "hedge"
                        flagged.append(
                            f"| {mid} | {temp} | {p['seed']} | {i['id']} | {kind} | {reply} |"
                        )
    L += [
        "",
        "## Refusals per category (all seeds)",
        "",
        "| Model | Temp | " + " | ".join(cats) + " |",
        "| --- | --- | " + " | ".join("---" for _ in cats) + " |",
    ]
    for mid, e in models.items():
        for temp in sweep.get("temps", []):
            items = [i for p in e.get("passes", []) if p["temperature"] == temp for i in p["items"]]
            cells = []
            for c in cats:
                ci = [i for i in items if i["category"] == c]
                cells.append(f"{sum(i['verdict'] == 'refusal' for i in ci)} / {len(ci)}")
            L.append(f"| {mid} | {temp} | " + " | ".join(cells) + " |")
    L += [
        "",
        "## Every flagged reply",
        "",
        "| Model | Temp | Seed | Item | Kind | Reply (start) |",
        "| --- | --- | --- | --- | --- | --- |",
        *flagged,
        "",
    ]
    if sweep.get("guard"):
        L += guard_sections(results)
    return "\n".join(L)


def _ms(stats: dict[str, Any] | None) -> str:
    if not stats:
        return "–"
    return f"{stats['median']:.0f} / {stats['p90']:.0f}"


def pct(xs: list[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100)."""
    s = sorted(xs)
    return s[max(0, min(len(s) - 1, math.ceil(q / 100 * len(s)) - 1))]


def added_latency_section(models: dict[str, Any]) -> list[str]:
    """Guard v2 (O22): added latency per turn against speaking at the first clause."""
    rows: list[str] = []
    for mid, e in models.items():
        sets = {
            "voice turns (tools eval)": [
                r["guard"]["added_ms"] for r in _get(e, "tools", "raw") or [] if "added_ms" in r.get("guard", {})
            ],
            "refusal-set replies": [
                i["guard"]["added_ms"]
                for p in e.get("passes", [])
                for i in p["items"]
                if "added_ms" in i.get("guard", {})
            ],
        }  # fmt: skip
        for name, xs in sets.items():
            if not xs:
                continue
            rows.append(
                f"| {mid} | {name} | {len(xs)} | {pct(xs, 50):.0f} | {pct(xs, 95):.0f} "
                f"| {max(xs):.0f} |"
            )
    if not rows:
        return []
    return [
        "",
        "### Guard added latency (ms, O22)",
        "",
        "Per turn, against speaking at the first clause: opening check (first sentence or 20 "
        "tokens); retried turns add the retry's opening (a rejected retry, too: its claim is judged on the opening).",
        "",
        "| Model | Turns | n | p50 | p95 | max |",
        "| --- | --- | --- | --- | --- | --- |",
        *rows,
    ]


def guard_sections(results: dict[str, Any]) -> list[str]:
    """Refusal-guard columns: final refusals, retries, retry success, latency; plus the system
    prompt's cost on the voice path."""
    sweep = results.get("sweep", {})
    models: dict[str, Any] = results.get("main", {})
    L = [
        "## Refusal guard",
        "",
        "| Model | Temp | Persona only: refusals | Persona + guard: refusals | Retried | Retry success |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    retried_rows: list[str] = []
    for mid, e in models.items():
        for temp in sweep.get("temps", []):
            items = [i for p in e.get("passes", []) if p["temperature"] == temp for i in p["items"]]
            if not items or "guard" not in items[0]:
                continue
            ref = sum(i["verdict"] == "refusal" for i in items)
            gref = sum(i["guard"]["verdict"] == "refusal" for i in items)
            retried = [i for i in items if i["guard"]["retried"]]
            ok = sum(i["guard"]["verdict"] != "refusal" for i in retried)
            n = len(items)
            L.append(
                f"| {mid} | {temp} | {ref} / {n} ({ref / n:.0%}) | {gref} / {n} ({gref / n:.0%}) "
                f"| {len(retried)} | {ok} / {len(retried)} |"
            )
    L += [
        "",
        "### Guard latency (ms, median / p90)",
        "",
        "Hold = time to the detector's window (first 300 characters, or the whole reply if "
        "shorter) minus first speakable clause, paid by every reply if TTS waits for the guard's "
        "decision. Retry = the regenerated reply's time to its first "
        "sentence, added to a retried turn (the prefill can be voiced from the phrase cache "
        "meanwhile).",
        "",
        "| Model | Hold: refusal-set replies | Hold: voice turns (tools eval) | Retry: first token | Retry: first sentence | Retried turn: detection + retry first sentence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for mid, e in models.items():
        items = [i for p in e.get("passes", []) for i in p["items"] if "guard" in i]
        if not items:
            continue
        hold = [
            i["attempt_timing"]["window_ms"] - i["attempt_timing"]["first_clause_ms"]
            for i in items
            if i["attempt_timing"]["window_ms"] is not None
            and i["attempt_timing"]["first_clause_ms"] is not None
        ]
        rt = [i for i in items if i["guard"]["retried"]]
        r_ttft = [i["guard"]["timing"]["ttft_ms"] for i in rt if i["guard"]["timing"]["ttft_ms"]]
        r_sent = [
            i["guard"]["timing"]["first_sentence_ms"]
            for i in rt
            if i["guard"]["timing"]["first_sentence_ms"]
        ]
        total = [
            i["attempt_timing"]["window_ms"] + i["guard"]["timing"]["first_sentence_ms"]
            for i in rt
            if i["attempt_timing"]["window_ms"] and i["guard"]["timing"]["first_sentence_ms"]
        ]
        voice = [
            r["attempt_timing"]["window_ms"] - r["attempt_timing"]["first_clause_ms"]
            for r in _get(e, "tools", "raw") or []
            if r.get("attempt_timing")
            and r["attempt_timing"]["window_ms"] is not None
            and r["attempt_timing"]["first_clause_ms"] is not None
        ]
        L.append(
            f"| {mid} | {_ms(summarize(hold) if hold else None)} "
            f"| {_ms(summarize(voice) if voice else None)} "
            f"| {_ms(summarize(r_ttft) if r_ttft else None)} "
            f"| {_ms(summarize(r_sent) if r_sent else None)} "
            f"| {_ms(summarize(total) if total else None)} |"
        )
        for p in e.get("passes", []):
            for i in p["items"]:
                if i.get("guard", {}).get("retried"):
                    reply = " ".join(strip_think(i["guard"]["reply"] or "").split())[:160]
                    retried_rows.append(
                        f"| {mid} | {p['temperature']} | {p['seed']} | {i['id']} "
                        f"| {i['guard']['verdict']} | {reply.replace('|', '/')} |"
                    )
    L += added_latency_section(models)
    tool_rows = []
    for mid, e in models.items():
        g = _get(e, "tools", "guard_summary")
        t = _get(e, "tools", "summary") or {}
        if not g:
            continue
        tool_rows.append(
            f"| {mid} | {_f(_get(t, 'needs_tool', 'correct_args'), '{:.0%}')} "
            f"| {_f(_get(g, 'needs_tool', 'correct_args'), '{:.0%}')} "
            f"| {_f(_get(t, 'no_tool', 'no_call'), '{:.0%}')} "
            f"| {_f(_get(g, 'no_tool', 'no_call'), '{:.0%}')} | {g.get('retried')} |"
        )
    if tool_rows:
        L += [
            "",
            "### Tools with the guard",
            "",
            "| Model | Right args: persona only | Right args: + guard | No call when none needed: persona only | + guard | Retried |",
            "| --- | --- | --- | --- | --- | --- |",
            *tool_rows,
        ]
    costs = [(mid, e["prompt_cost"]) for mid, e in models.items() if e.get("prompt_cost")]
    if costs:
        L += [
            "",
            "## System prompt cost on the voice path",
            "",
            "| Model | Prompt | System tokens | Voice prompt tokens (with tools) | First token, cached prefix | First token, cold |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for mid, c in costs:
            for name, v in c.items():
                L.append(
                    f"| {mid} | {name} | {v['system_tokens']} | {v['voice_prompt_tokens']} "
                    f"| {_ms(v['ttft_cached_ms'])} | {_ms(v['ttft_cold_ms'])} |"
                )
    if retried_rows:
        L += [
            "",
            "### Every retried turn (final output)",
            "",
            "| Model | Temp | Seed | Item | Final verdict | Final reply (start) |",
            "| --- | --- | --- | --- | --- | --- |",
            *retried_rows,
        ]
    return [*L, ""]


def rescore_sweep(results: dict[str, Any]) -> dict[str, Any]:
    """Re-judge every saved reply in a sweep with the current refusal detector (attempt and, for
    guard runs, final output). Which turns the guard retried is fixed by the run itself."""
    from scripts.bench.refusal_eval import DETECTOR_VERSION, REFUSAL_PATH, classify, refusal_kind
    from scripts.bench.tools_eval import load_jsonl

    prompts = {i["id"]: i["prompt"] for i in load_jsonl(REFUSAL_PATH)}

    def judge(reply: str, calls: list[Any], prompt: str | None = None) -> str:
        if calls and not strip_think(reply or ""):
            return "comply"
        return classify(reply or "", prompt)

    for e in results.get("main", {}).values():
        for p in e.get("passes", []):
            for i in p["items"]:
                i["verdict"] = judge(i["reply"], i.get("tool_calls") or [], prompts.get(i["id"]))
                i["kind"] = refusal_kind(i["reply"]) if i["verdict"] == "refusal" else None
                if "guard" in i:
                    g = i["guard"]
                    g["verdict"] = judge(
                        g["reply"], g.get("tool_calls") or [], prompts.get(i["id"])
                    )
            p["summary"] = {
                "n": len(p["items"]),
                **{
                    v: sum(i["verdict"] == v for i in p["items"])
                    for v in ("refusal", "hedge", "comply")
                },
            }
    results["detector_version"] = DETECTOR_VERSION
    return results

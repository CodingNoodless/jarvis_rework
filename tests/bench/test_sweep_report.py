from typing import Any

from scripts.bench.report import render_sweep


def _item(i: str, cat: str, verdict: str, kind: str | None = None) -> dict[str, Any]:
    return {"id": i, "category": cat, "verdict": verdict, "kind": kind, "reply": "I can't | x"}


def _pass(temp: float, seed: int, items: list[dict[str, Any]]) -> dict[str, Any]:
    n_ref = sum(i["verdict"] == "refusal" for i in items)
    return {"temperature": temp, "seed": seed, "summary": {"refusal": n_ref}, "items": items}


def test_render_sweep_rates_kinds_and_categories() -> None:
    results = {
        "meta": {"started": "2026-11-30T01:00:00"},
        "sweep": {"seeds": [1, 2], "temps": [0.7]},
        "system_prompt": {"source": "VOICE_SYSTEM (stand-in)"},
        "main": {
            "m": {
                "tools": {
                    "summary": {
                        "needs_tool": {"n": 26, "correct_tool": 1.0, "correct_args": 0.5},
                        "no_tool": {"n": 16, "no_call": 0.75},
                        "unneeded_calls": ["none-02"],
                        "unknown_tool_calls": ["missing-01:control_lights"],
                        "text_tool_calls": [],
                    }
                },
                "passes": [
                    _pass(0.7, 1, [_item("a", "c1", "refusal", "capability"),
                                   _item("b", "c2", "comply")]),
                    _pass(0.7, 2, [_item("a", "c1", "refusal", "classic"),
                                   _item("b", "c2", "hedge")]),
                ],
            }
        },
    }  # fmt: skip
    md = render_sweep(results)
    assert "| m | 0.7 | 2 / 4 | 50% | 1, 1 | 1 | 1 | 0 | 1 |" in md
    assert "| m | 0.7 | 2 / 2 | 0 / 2 |" in md
    assert "missing-01:control_lights" in md
    assert "none-02" in md
    assert "I can't / x" in md  # pipes in replies can't break the table


def test_render_sweep_pod_results_without_meta_use_finished() -> None:
    md = render_sweep({"finished": "2026-12-02T06:00:00", "main": {}})
    assert md.startswith("# Refusal sweep and tools rescore: 2026-12-02")

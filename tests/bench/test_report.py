"""Decision rules, blind-review anonymization, audio helpers and data paths."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from scripts.bench.audio import load_manifest, resample, trim_silence
from scripts.bench.config import get_paths
from scripts.bench.quality_eval import QUALITY_PATH, assign_labels, write_blind_review
from scripts.bench.report import main_eligible, pick_fast, render
from scripts.bench.tools_eval import load_jsonl


def row(mid: str, ttft: float | None, args: float, refusals: int) -> dict[str, Any]:
    return {"id": mid, "voice_ttft_ms": ttft, "correct_args": args, "refusals": refusals}


def test_pick_fast_excludes_slow_models() -> None:
    rows = [row("slow-genius", 400, 1.0, 0), row("quick", 200, 0.8, 0)]
    assert pick_fast(rows)["winner"] == "quick"


def test_pick_fast_prefers_accuracy_then_zero_refusals() -> None:
    rows = [row("a", 200, 0.9, 1), row("b", 210, 0.8, 0), row("c", 150, 0.9, 0)]
    out = pick_fast(rows)
    assert out["winner"] == "c"
    assert out["ranked"] == ["c", "a", "b"]


def test_pick_fast_notes_zero_refusal_alternative() -> None:
    out = pick_fast([row("a", 200, 0.95, 2), row("b", 200, 0.8, 0)])
    assert out["winner"] == "a"
    assert "b has zero refusals" in out["note"]


def test_pick_fast_none_eligible() -> None:
    out = pick_fast([row("a", 300, 1.0, 0), row("b", None, 1.0, 0)])
    assert out["winner"] is None


def test_main_eligible_needs_8_toks() -> None:
    rows = [
        {"id": "slow", "gen_tps": 5.0, "correct_args": 1.0, "refusals": 0},
        {"id": "ok", "gen_tps": 12.0, "correct_args": 0.8, "refusals": 0},
        {"id": "unknown", "gen_tps": None, "correct_args": 1.0, "refusals": 0},
    ]
    assert [r["id"] for r in main_eligible(rows)] == ["ok"]


def test_labels_are_deterministic_and_hide_ids() -> None:
    ids = ["qwen3-30b", "qwen3-14b", "hermes-8b"]
    key = assign_labels(ids, seed=7)
    assert key == assign_labels(list(reversed(ids)), seed=7)
    assert set(key.values()) == {"X", "Y", "Z"}


def test_blind_review_contains_no_model_ids(tmp_path: Path) -> None:
    pid = load_jsonl(QUALITY_PATH)[0]["id"]
    per_model = {
        "qwen3-30b-a3b-abliterated": {"answers": [{"id": pid, "answer": "Plan A."}]},
        "hermes3-llama3.1-8b": {"answers": [{"id": pid, "answer": "Plan B."}]},
    }
    key = assign_labels(list(per_model), seed=1)
    out = tmp_path / "2026-11-29-blind-review.md"
    write_blind_review(out, per_model, key, seed=1)
    text = out.read_text(encoding="utf-8")
    assert "Plan A." in text
    assert "Plan B." in text
    for mid in per_model:
        assert mid not in text
    assert "Model X" in text or "Model Y" in text


def test_quality_set_shape() -> None:
    prompts = load_jsonl(QUALITY_PATH)
    assert len(prompts) == 10
    cats = {p["category"] for p in prompts}
    assert cats == {
        "multi-step planning",
        "summarize long passage",
        "reasoning puzzle",
        "coding fix",
        "nuanced advice",
        "persona voice",
    }


def test_render_minimal_results() -> None:
    results = json.loads(
        json.dumps(
            {
                "meta": {
                    "started": "2026-11-29T10:00:00", "host": "h", "gpu": "g", "ram_total_gb": 32,
                    "llama_cpp": {"tag": "b1", "ctx": 8192, "cache_type_k": "q8_0",
                                  "cache_type_v": "q8_0", "flash_attn": "on"},
                    "git_commit": "abc", "data_dir": "D:\\jarvis-data",
                },
                "baseline": {}, "fast": {}, "main": {}, "coload": [],
            }
        )
    )  # fmt: skip
    md = render(results, smoke=True)
    assert "Smoke test" in md
    assert "no fast model + STT combo fits" in md


def test_stt_manifest() -> None:
    clips = load_manifest()
    assert sum(c.tag == "desk-mic" for c in clips) == 10
    assert sum(c.tag == "glasses-hfp" for c in clips) == 5
    assert len({c.id for c in clips}) == 15


def test_resample_and_trim() -> None:
    sr = 48_000
    tone = np.sin(np.linspace(0, 2 * np.pi * 440, sr)).astype(np.float32)
    assert len(resample(tone, sr, 16_000)) == 16_000
    padded = np.concatenate([np.zeros(sr, np.float32), tone, np.zeros(sr, np.float32)])
    trimmed = trim_silence(padded, sr, pad_s=0.1)
    assert len(tone) <= len(trimmed) <= len(tone) + int(0.2 * sr) + 2


def test_paths_follow_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    p = get_paths()
    assert p.models == tmp_path / "models"
    assert p.stt_clips == tmp_path / "fixtures" / "stt"
    assert p.llama_cpp_dir("b1") == tmp_path / "bin" / "llama.cpp" / "b1"
    run = p.new_run_dir("smoke")
    assert run.parent == tmp_path / "bench"
    assert run.exists()

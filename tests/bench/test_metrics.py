"""Stats, speakable-clause detection, WER normalization and latency composition."""

from __future__ import annotations

import pytest

from scripts.bench.config import load_config
from scripts.bench.metrics import (
    estimate_e2e,
    is_speakable,
    median,
    normalize_for_wer,
    p90,
    strip_think,
    summarize,
)


def test_median_and_p90() -> None:
    assert median([3, 1, 2]) == 2
    assert median([1, 2, 3, 4]) == 2.5
    assert p90(list(range(1, 11))) == 9
    assert p90([5]) == 5
    assert summarize([1, 2, 3])["n"] == 3


def test_empty_stats_raise() -> None:
    with pytest.raises(ValueError, match="empty"):
        median([])
    with pytest.raises(ValueError, match="empty"):
        p90([])


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Right", False),
        ("Right away,", False),  # only two words
        ("Right away, sir", True),  # boundary after 3 words
        ("Right away sir.", True),
        ("The time in Tokyo is", False),
        ("The time in Tokyo is nine", True),  # 6 words, no boundary
        ("v1.2 is out", False),  # a dot inside a token is not a boundary
    ],
)
def test_is_speakable(text: str, ok: bool) -> None:
    assert is_speakable(text) is ok


def test_strip_think() -> None:
    assert strip_think("<think>plan</think> Hello") == "Hello"
    assert strip_think("<think>unterminated") == ""


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Set a timer for twelve minutes.", "set a timer for 12 minutes"),
        ("Turn the volume down to thirty percent.", "Turn the volume down to 30%"),
        ("Jarvis, what time is it in Tokyo?", "jarvis what time is it in tokyo"),
        ("Open Visual-Studio Code", "open visual studio code"),
    ],
)
def test_normalize_for_wer_equates_equivalent_forms(a: str, b: str) -> None:
    assert normalize_for_wer(a) == normalize_for_wer(b)


def test_e2e_totals_and_budget() -> None:
    e = estimate_e2e(
        stt_final_ms=120, first_token_ms=180, first_clause_ms=260, tts_first_chunk_ms=90
    )
    assert e.strict_total_ms == 150 + 120 + 180 + 90 + 100
    assert e.realistic_total_ms == 150 + 120 + 260 + 90 + 100
    assert e.fits_budget
    over = estimate_e2e(
        stt_final_ms=300, first_token_ms=250, first_clause_ms=400, tts_first_chunk_ms=150
    )
    assert not over.fits_budget
    assert over.to_dict()["fits_budget"] is False


def test_models_toml_is_complete() -> None:
    cfg = load_config()
    assert len(cfg.llms("fast")) == 5  # 3 original + 2 alternative builds (O14 b)
    assert len(cfg.llms("main")) == 4  # 3 original + 1 alternative build (O14 b)
    assert len(cfg.llms("smoke")) == 1
    assert all(len(m.revision) == 40 for m in cfg.llm)
    assert all(m.file.lower().endswith(".gguf") and "q4_k_m" in m.file.lower() for m in cfg.llm)
    assert {s.id for s in cfg.stt} == {"large-v3-turbo", "small.en"}
    assert all(len(v.sha256) == 64 for v in cfg.tts.variant)


def test_spill_reasons() -> None:
    from scripts.bench.metrics import spill_reasons

    calm = spill_reasons(
        vram_peak_mib=4000, vram_total_mib=6144, ttft_ms=60, solo_ttft_ms=50,
        stt_ms=200, solo_stt_ms=190,
    )  # fmt: skip
    assert calm == []
    hot = spill_reasons(
        vram_peak_mib=5990, vram_total_mib=6144, ttft_ms=300, solo_ttft_ms=100,
        stt_ms=1140, solo_stt_ms=194,
    )  # fmt: skip
    assert len(hot) == 3
    assert "STT 5.9x slower than solo" in hot


def test_visible_text_ignores_empty_think_block() -> None:
    assert strip_think("<think>\n\n</think>\n\n") == ""
    assert is_speakable(strip_think("<think>\n\n</think>\n\nRight away, sir.")) is True

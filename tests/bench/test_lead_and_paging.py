from typing import Any

from scripts.bench.report import e2e_rows, render, tts_lead_chunk_ms
from scripts.bench.tts_bench import lead_text


def _ms(median: float) -> dict[str, float]:
    return {"median": median, "p90": median}


def _results() -> dict[str, Any]:
    return {
        "meta": {
            "started": "2026-11-29T12:00:00",
            "host": "h",
            "gpu": "g",
            "ram_total_gb": 32,
            "llama_cpp": {
                "tag": "b1",
                "ctx": 8192,
                "cache_type_k": "q8_0",
                "cache_type_v": "q8_0",
                "flash_attn": "on",
            },
            "git_commit": "abc",
            "data_dir": "D:\\d",
        },
        "fast": {},
        "tts": [
            {
                "id": "fp32",
                "load_s": 1.0,
                "ack": {"first_chunk_ms": _ms(400)},
                "reply": {"first_chunk_ms": _ms(600)},
                "lead": {"2": {"first_chunk_ms": _ms(120)}, "3": {"first_chunk_ms": _ms(140)}},
            },
            {
                "id": "int8",
                "load_s": 1.0,
                "ack": {"first_chunk_ms": _ms(450)},
                "reply": {"first_chunk_ms": _ms(650)},
                "lead": {"2": {"first_chunk_ms": _ms(130)}},
            },
        ],
        "coload": [
            {
                "fast": "f",
                "stt": "s",
                "stt_final_ms": _ms(150),
                "voice_ttft_ms": _ms(60),
                "voice_first_clause_ms": _ms(150),
                "possible_spill": [],
                "memory": {},
            }
        ],
        "main": {
            "m": {
                "paging_affected": True,
                "memory": {"ram_peak_used_mib": 30000, "vram_peak_mib": 5000},
            }
        },
    }


def test_lead_text_takes_first_words_without_punctuation() -> None:
    assert lead_text("The lab lights are dimmed, sir.", 2) == "The lab"
    assert lead_text("Right away, sir.", 2) == "Right away"


def test_fastest_lead_chunk_across_variants() -> None:
    assert tts_lead_chunk_ms(_results()) == ("fp32", "2", 120)


def test_e2e_lead_total_swaps_only_the_tts_term() -> None:
    row = e2e_rows(_results())[0]
    assert row["realistic_total_ms"] == 150 + 150 + 150 + 400 + 100
    assert row["lead_total_ms"] == 150 + 150 + 150 + 120 + 100
    assert row["fits_budget"] is False
    assert row["lead_fits_budget"] is True


def test_render_marks_paging_and_lead_only_fit() -> None:
    md = render(_results(), smoke=False)
    assert "**paging-affected**" in md
    assert "fit(s) only with the lead-chunk split" in md


def test_placement_summary_compacts_expert_overrides() -> None:
    from scripts.bench.report import placement_summary

    fit = r'-c 8192 -ngl 49 -ot "blk\.9\.ffn_(gate|up).*=CPU,blk\.10\.ffn_(up)_(ch|)exps=CPU"'
    assert placement_summary(fit) == "-c 8192 -ngl 49; FFN/expert weights of blocks 9–10 on CPU"
    assert placement_summary("-c 8192 -ngl 19") == "-c 8192 -ngl 19"
    assert placement_summary(None) == "–"

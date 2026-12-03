# ruff: noqa: E501
"""The live run's word error rate pairs each prompt with the turn JARVIS answered (O44)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.bench_latency import stt_wer

pytest.importorskip("jiwer")


def test_wer_pairs_by_prompt_not_by_order() -> None:
    # prompt 1 needed a retry (a lone wake word first), prompt 2 was missed, prompt 3 heard
    meta = {
        "prompts": ["Hey Jarvis, good morning.", "Hey Jarvis, what time is it?", "Hey Jarvis, name three planets."],
        "transcripts": [("you", "Hey Jarvis.", 0.0), ("you", "Hey Jarvis, good morning.", 1.0),
                        ("jarvis", "Good morning, sir.", 2.0), ("you", "Hey Jarvis, name three planets.", 3.0),
                        ("jarvis", "Mercury, Venus and Mars, sir.", 4.0)],
        "heard": {"1": "Hey Jarvis, good morning.", "3": "Hey Jarvis, name three planets."},
    }  # fmt: skip
    r = stt_wer(meta)
    assert r is not None
    assert r["n"] == 2
    assert r["wer"] == 0.0


def test_wer_falls_back_to_order_for_older_runs() -> None:
    meta = {
        "prompts": ["Hey Jarvis, good morning."],
        "transcripts": [("you", "Hey Jarvis, good morning.", 0.0)],
    }
    r = stt_wer(meta)
    assert r is not None
    assert r["wer"] == 0.0


def test_report_never_overwrites_a_written_report(tmp_path: Path) -> None:
    from scripts.bench_latency import report_path

    run = tmp_path / "latency-20261202-000000-selftest"
    assert report_path(run, None) == run / "report.md"
    doc = tmp_path / "2026-12-02-voice-latency-selftest.md"
    assert report_path(run, doc) == doc
    doc.write_text("written up by hand", encoding="utf-8")
    with pytest.raises(SystemExit, match="exists"):
        report_path(run, doc)
    assert report_path(run, doc, force=True) == doc

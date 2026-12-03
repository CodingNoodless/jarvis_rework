"""Spans carry the request ID and measured times; the JSONL sink writes them off-thread."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from core.telemetry import JsonlSink, MemorySink, Telemetry, new_request_id, now_ms


def test_span_records_duration_and_request_id() -> None:
    sink = MemorySink()
    tel = Telemetry(sink)
    rid = new_request_id()
    with tel.span("stt_final", words=3) as extra:
        extra["text_chars"] = 12
    (rec,) = sink.records
    assert rec["name"] == "stt_final"
    assert rec["request_id"] == rid
    assert rec["words"] == 3
    assert rec["text_chars"] == 12
    assert isinstance(rec["dur_ms"], float)
    assert rec["dur_ms"] >= 0


def test_record_uses_given_times() -> None:
    sink = MemorySink()
    t0 = now_ms()
    sp = Telemetry(sink).record("gate", t0, t0 + 640.0, clock="audio")
    assert sp.duration_ms == 640.0
    assert sink.records[0]["dur_ms"] == 640.0
    assert sink.records[0]["clock"] == "audio"


def test_jsonl_sink_appends_lines(tmp_path: Path) -> None:
    sink = JsonlSink(tmp_path)
    tel = Telemetry(sink)
    tel.event("wake", score=0.91)
    tel.record("tts_first_chunk", 1.0, 2.5)
    sink.close()
    lines = sink.path_for(datetime.now()).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["name"] for x in lines] == ["wake", "tts_first_chunk"]

"""Request IDs and latency spans: every voice-path stage emits one.

Spans are structured JSON lines in `<data_dir>/logs/voice-YYYYMMDD.jsonl`, written by a
background thread so the event loop never waits on disk. All times are ms on `now_ms()`
(`time.perf_counter`); the local audio backend converts its ADC / DAC clock onto it.
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Protocol

from core.interfaces.types import Span

type Attr = str | int | float | bool | None
type Record = dict[str, Attr]

_request_id: ContextVar[str] = ContextVar("request_id", default="-")


def now_ms() -> float:
    """The process clock for every span, in ms."""
    return time.perf_counter() * 1000.0


def new_request_id() -> str:
    """A fresh request ID, set for the current context (task) and returned."""
    rid = uuid.uuid4().hex[:12]
    _request_id.set(rid)
    return rid


def request_id() -> str:
    return _request_id.get()


class SpanSink(Protocol):
    def emit(self, record: Record) -> None: ...


class MemorySink:
    """Keeps records in memory (tests, the latency benchmark)."""

    def __init__(self) -> None:
        self.records: list[Record] = []

    def emit(self, record: Record) -> None:
        self.records.append(record)


class JsonlSink:
    """Appends records to a daily JSONL file from a background thread."""

    def __init__(self, log_dir: Path, prefix: str = "voice") -> None:
        self.log_dir = log_dir
        self.prefix = prefix
        self._q: queue.SimpleQueue[Record | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="telemetry", daemon=True)
        self._thread.start()

    def path_for(self, day: datetime) -> Path:
        return self.log_dir / f"{self.prefix}-{day:%Y%m%d}.jsonl"

    def emit(self, record: Record) -> None:
        self._q.put(record)

    def close(self) -> None:
        self._q.put(None)
        self._thread.join(timeout=5)

    def _run(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        while (rec := self._q.get()) is not None:
            with self.path_for(datetime.now()).open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class Telemetry:
    """Emits spans and events, tagged with the current request ID."""

    def __init__(self, sink: SpanSink) -> None:
        self.sink = sink

    def record(self, name: str, start_ms: float, end_ms: float, **attrs: Attr) -> Span:
        """A span measured elsewhere (e.g. on the audio clock)."""
        sp = Span(name, request_id(), start_ms, end_ms)
        self.sink.emit(
            {
                "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "kind": "span",
                "name": name,
                "request_id": sp.request_id,
                "start_ms": round(start_ms, 2),
                "end_ms": round(end_ms, 2),
                "dur_ms": round(sp.duration_ms, 2),
                **attrs,
            }
        )
        return sp

    @contextmanager
    def span(self, name: str, **attrs: Attr) -> Generator[Record]:
        """Times the block. Attributes added to the yielded dict are recorded with it."""
        extra: Record = dict(attrs)
        t0 = now_ms()
        try:
            yield extra
        finally:
            self.record(name, t0, now_ms(), **extra)

    def event(self, name: str, **attrs: Attr) -> None:
        self.sink.emit(
            {
                "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "kind": "event",
                "name": name,
                "request_id": request_id(),
                "at_ms": round(now_ms(), 2),
                **attrs,
            }
        )

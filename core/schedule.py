"""Timers, alarms and reminders on the Core (D65).

Items are kept in <data_dir>/schedule.json, so they survive a voice-loop restart and a sleep.
The voice loop asks for due lines in a gap in the conversation and speaks them unprompted, one
line each (owner, 2026-12-04): "Your pasta timer is done, sir." An item that fell due while
the PC slept is announced with the time it went off.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

Kind = Literal["timer", "alarm", "reminder"]
LATE_S = 120.0  # more than this late: say when it went off


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    kind: Kind
    label: str
    due: float  # epoch seconds
    created: float


def spoken_duration(seconds: float) -> str:
    s = round(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    parts = [f"{h} hour{'s' * (h != 1)}" if h else "", f"{m} minute{'s' * (m != 1)}" if m else "",
             f"{sec} second{'s' * (sec != 1)}" if sec and not h else ""]  # fmt: skip
    words = [p for p in parts if p]
    if not words:
        return "0 seconds"
    return words[0] if len(words) == 1 else " and ".join([", ".join(words[:-1]), words[-1]])


def clock_time(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M")


def announcement(item: Item, now: float) -> str:
    late = now - item.due > LATE_S
    when = f" at {clock_time(item.due)}" if late else ""
    if item.kind == "timer":
        name = f"{item.label} timer" if item.label else "timer"
        return f"Your {name} went off{when}, sir." if late else f"Your {name} is done, sir."
    if item.kind == "alarm":
        return (f"Your alarm went off{when}, sir." if late
                else f"It's {clock_time(item.due)}, sir. Your alarm.")  # fmt: skip
    return f"Reminder, sir{', from ' + clock_time(item.due) if late else ''}: {item.label}."


class Scheduler:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self._items: list[Item] = self._load()

    def _load(self) -> list[Item]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return [Item(**r) for r in raw]
        except (ValueError, TypeError, KeyError):
            return []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(i) for i in self._items], indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, kind: Kind, label: str, due: float) -> Item:
        item = Item(uuid.uuid4().hex[:8], kind, label.strip(), due, self.clock())
        with self._lock:
            self._items.append(item)
            self._items.sort(key=lambda i: i.due)
            self._save()
        return item

    def items(self) -> list[Item]:
        with self._lock:
            return list(self._items)

    def cancel(self, label: str | None = None, kind: Kind | None = None) -> list[Item]:
        """Cancel items matching a label (case-insensitive substring) and/or kind; with neither,
        the next one due."""
        with self._lock:
            pool = [i for i in self._items if kind is None or i.kind == kind]
            if label:
                gone = [i for i in pool if label.lower().strip() in i.label.lower()]
            else:
                gone = pool[:1]
            self._items = [i for i in self._items if i not in gone]
            if gone:
                self._save()
            return gone

    def next_due(self) -> float | None:
        with self._lock:
            return self._items[0].due if self._items else None

    def pop_due(self) -> list[str]:
        """Remove the due items and return their spoken lines (empty if none is due)."""
        now = self.clock()
        with self._lock:
            if not self._items or self._items[0].due > now:
                return []
            due = [i for i in self._items if i.due <= now]
            self._items = [i for i in self._items if i.due > now]
            self._save()
        return [announcement(i, now) for i in due]

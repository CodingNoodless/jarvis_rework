"""The launcher's plain-text log: <data_dir>/logs/launcher-YYYYMMDD.log, one line per event,
for reading when something breaks. Event lines start with a tag the daily report counts:
START, STOP, RESTART, EXIT, ERROR, RESUME (from sleep), DEVICES, SERVER, PAUSE, UNPAUSE,
SUMMARY."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path


class LauncherLog:
    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self._lock = threading.Lock()

    def path_for(self, day: datetime) -> Path:
        return self.log_dir / f"launcher-{day:%Y%m%d}.log"

    def write(self, line: str) -> None:
        now = datetime.now()
        with self._lock:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with self.path_for(now).open("a", encoding="utf-8") as f:
                f.write(f"{now:%Y-%m-%d %H:%M:%S}  {line.rstrip()}\n")

    def event(self, tag: str, message: str) -> None:
        self.write(f"{tag:<8} {message}")

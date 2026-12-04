"""Timers, alarms and reminders (D65): lines, persistence, lateness."""

from __future__ import annotations

from pathlib import Path

from core.schedule import Scheduler, clock_time, spoken_duration
from tools.timers import make_set_timer


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


def test_spoken_durations() -> None:
    assert spoken_duration(600) == "10 minutes"
    assert spoken_duration(90) == "1 minute and 30 seconds"
    assert spoken_duration(3600 + 300) == "1 hour and 5 minutes"
    assert spoken_duration(45) == "45 seconds"


async def test_timer_lines_and_persistence(tmp_path: Path) -> None:
    clock = Clock()
    s = Scheduler(tmp_path / "schedule.json", clock)
    out = await make_set_timer(s).run({"duration_seconds": 600, "label": "pasta"})
    assert out["say"] == "Pasta timer set for 10 minutes, sir."  # type: ignore[index]
    await make_set_timer(s).run({"duration_seconds": 60})
    assert s.pop_due() == []
    s2 = Scheduler(tmp_path / "schedule.json", clock)  # a restart keeps them
    assert len(s2.items()) == 2
    clock.t += 61
    assert s2.pop_due() == ["Your timer is done, sir."]
    start = clock.t - 61
    clock.t += 700  # the PC slept: 161 s late
    assert s2.pop_due() == [f"Your pasta timer went off at {clock_time(start + 600)}, sir."]
    assert s2.items() == []


def test_reminder_alarm_and_cancel(tmp_path: Path) -> None:
    clock = Clock()
    s = Scheduler(tmp_path / "s.json", clock)
    s.add("reminder", "call Mum", clock.t + 10)
    s.add("timer", "tea", clock.t + 20)
    assert [i.label for i in s.cancel("TEA")] == ["tea"]
    clock.t += 11
    assert s.pop_due() == ["Reminder, sir: call Mum."]


def test_duration_labels_are_dropped() -> None:
    from tools.timers import clean_label

    for dur in ("ninety seconds", "one hour and a half", "10 minutes", "an hour", "2 mins"):
        assert clean_label(dur) == "", dur
    for real in ("pasta", "check oven", "tea", "laundry"):
        assert clean_label(real) == real

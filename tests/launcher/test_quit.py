"""Quit must end the process even if the tray loop doesn't stop (2026-12-07)."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

import launcher.__main__ as m


class Rec:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.fail = fail

    def quit(self) -> None:
        self.calls.append("sup.quit")
        if self.fail:
            raise RuntimeError("boom")

    def stop(self) -> None:
        self.calls.append("icon.stop")

    def event(self, tag: str, msg: str) -> None:
        self.calls.append(tag)


class FakeTimer:
    made: ClassVar[list[FakeTimer]] = []

    def __init__(self, delay: float, fn: Any, args: tuple[Any, ...]) -> None:
        self.delay, self.fn, self.args, self.started, self.daemon = delay, fn, args, False, False
        FakeTimer.made.append(self)

    def start(self) -> None:
        self.started = True


@pytest.mark.parametrize("fail", [False, True])
def test_quit_arms_a_forced_exit_and_stops_the_icon(
    monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    FakeTimer.made.clear()
    monkeypatch.setattr(m.threading, "Timer", FakeTimer)
    tray: Any = object.__new__(m.Tray)
    rec = Rec(fail)
    tray.sup, tray.icon, tray.log = rec, rec, rec
    if fail:
        with pytest.raises(RuntimeError):
            tray._quit()
    else:
        tray._quit()
    (t,) = FakeTimer.made
    assert t.started
    assert t.daemon
    assert t.fn is m.os._exit
    assert t.delay == m.QUIT_GRACE_S
    assert rec.calls[-1] == "icon.stop"  # even when the supervisor's quit fails

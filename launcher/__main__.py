"""The JARVIS tray app (D61).

    uv run python -m launcher              # run it (the JARVIS shortcut does this via pythonw)
    uv run python -m launcher --install    # Start-menu, desktop and Startup shortcuts

One instance at a time. Quit stops the voice loop and the llama-server; it is the voice kill
switch for Phase 1.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from launcher.log import LauncherLog
from launcher.profiles import DEFAULT_PROFILES, parse_profiles
from launcher.supervisor import LlamaServer, Status, Supervisor, VoiceChild

COLOURS = {
    "idle": (46, 204, 113), "listening": (46, 204, 113), "follow_up": (46, 204, 113),
    "thinking": (52, 152, 219), "speaking": (52, 152, 219),
    "starting": (241, 196, 15), "restarting": (241, 196, 15),
    "waiting for devices": (230, 126, 34), "paused": (149, 165, 166), "stopped": (192, 57, 43),
}  # fmt: skip


def icon_image(state: str) -> Any:
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    rgb = COLOURS.get(state, (192, 57, 43))
    d.ellipse((4, 4, 60, 60), fill=(*rgb, 255))
    d.ellipse((20, 20, 44, 44), fill=(255, 255, 255, 230))  # the arc reactor
    return img


QUIT_GRACE_S = 5.0  # after Quit, the process exits within this even if the tray loop hangs


def single_instance() -> bool:
    """False if another launcher is running (a named mutex)."""
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType, reportAttributeAccessIssue]
    kernel32.CreateMutexW(None, False, "Local\\JARVIS-launcher")  # pyright: ignore[reportUnknownMemberType]
    return kernel32.GetLastError() != 183  # pyright: ignore[reportUnknownMemberType]  # ERROR_ALREADY_EXISTS


def open_path(p: Path) -> None:
    with contextlib.suppress(OSError):
        os.startfile(p)  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]


class Tray:
    def __init__(self) -> None:
        import pystray

        from core.config import get_settings
        from launcher import devices, shortcuts

        self.settings = s = get_settings()
        self.data_dir = s.data_dir
        self.log = LauncherLog(s.data_dir / "logs")
        self.shortcuts = shortcuts
        profiles = (
            parse_profiles(s.audio_profiles) if s.audio_profiles.strip() else DEFAULT_PROFILES
        )
        self.sup = Supervisor(
            profiles, self.log, scan=devices.scan, spawn=VoiceChild, server=LlamaServer(),
            on_status=self._status, on_notice=self._notice,
        )  # fmt: skip
        item, menu = pystray.MenuItem, pystray.Menu
        self.icon = pystray.Icon(
            "JARVIS", icon_image("starting"), "JARVIS: starting",
            menu=menu(
                item(lambda _: self._status_text(), None, enabled=False),
                menu.SEPARATOR,
                item("Pause listening", self._pause, checked=lambda _: self.sup.paused),
                item("Restart", lambda: self.sup.request_restart("restart from the tray")),
                menu.SEPARATOR,
                item("Today's summary", self._open_report),
                item("Today's log", lambda: open_path(self.log.path_for(datetime.now()))),
                item("Log folder", lambda: open_path(self.data_dir / "logs")),
                item("Start with Windows", self._autostart, checked=lambda _: self._autostart_on()),
                menu.SEPARATOR,
                item("Quit JARVIS", self._quit),
            ),
        )  # fmt: skip

    def _status_text(self) -> str:
        st = self.sup.status
        where = f" on {st.profile}" if st.profile else ""
        return f"{st.state}{where}" + (f": {st.detail}" if st.detail else "")

    def _notice(self, line: str) -> None:
        with contextlib.suppress(Exception):
            self.icon.notify(line, "JARVIS")

    def _status(self, st: Status) -> None:
        with contextlib.suppress(Exception):
            self.icon.icon = icon_image(st.state)
            self.icon.title = f"JARVIS: {self._status_text()}"[:127]
            self.icon.update_menu()

    def _pause(self) -> None:
        self.sup.set_paused(not self.sup.paused)

    def _open_report(self) -> None:
        from launcher.daily import write_report

        path, _ = write_report(self.data_dir, date.today())
        open_path(path)

    def _autostart_on(self) -> bool:
        with contextlib.suppress(Exception):
            return self.shortcuts.startup_link().exists()
        return False

    def _autostart(self) -> None:
        on = not self._autostart_on()
        self.shortcuts.set_autostart(on)
        self.log.event("SETTINGS", f"start with Windows {'on' if on else 'off'}")

    def _quit(self) -> None:
        # 2026-12-07: icon.stop() once left the tray loop running after a quit; the live process
        # kept the single-instance mutex, so every relaunch exited silently. Force the exit.
        timer = threading.Timer(QUIT_GRACE_S, os._exit, args=(0,))
        timer.daemon = True
        timer.start()
        try:
            self.sup.quit()
        finally:
            self.log.event("STOP", "launcher quitting")
            self.icon.stop()

    def _evening(self) -> None:
        """Post the daily summary once a day at JARVIS_DAILY_SUMMARY_AT (local time)."""
        from launcher.daily import write_report

        hh, mm = (int(x) for x in self.settings.daily_summary_at.split(":"))
        sent: date | None = None
        while not self.sup.quitting:
            now = datetime.now()
            if (now.hour, now.minute) >= (hh, mm) and sent != now.date():
                sent = now.date()
                try:
                    path, line = write_report(self.data_dir, now.date())
                    self.log.event("SUMMARY", f"{line} ({path})")
                    self.icon.notify(line, "JARVIS daily summary")
                except Exception as e:
                    self.log.event("ERROR", f"daily summary: {type(e).__name__}: {e}")
            time.sleep(30)

    def run(self) -> None:
        def setup(icon: Any) -> None:
            icon.visible = True
            self.sup.start()
            threading.Thread(target=self._evening, name="evening", daemon=True).start()

        self.icon.run(setup=setup)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--install", action="store_true", help="create the JARVIS shortcuts")
    ap.add_argument("--no-autostart", action="store_true", help="with --install: no Startup link")
    args = ap.parse_args(argv)
    if args.install:
        from launcher import shortcuts

        for p in shortcuts.install(autostart=not args.no_autostart):
            print("created", p)
        return 0
    if not single_instance():
        return 0
    Tray().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

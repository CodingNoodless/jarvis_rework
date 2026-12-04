"""Windows shortcuts for the launcher: Start menu, desktop and (optionally) Startup, all named
JARVIS.lnk, running `pythonw -m launcher` from the repo's venv with no console window.

Made through PowerShell's WScript.Shell (no extra dependency).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from launcher.supervisor import REPO

NAME = "JARVIS.lnk"


def _folder(which: str) -> Path:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", f"[Environment]::GetFolderPath('{which}')"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return Path(out.stdout.strip())


def startup_link() -> Path:
    return _folder("Startup") / NAME


def make(link: Path) -> None:
    target = REPO / ".venv" / "Scripts" / "pythonw.exe"
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); "
        "$s.TargetPath = $env:TARGET; $s.Arguments = '-m launcher'; "
        "$s.WorkingDirectory = $env:REPO; $s.Description = 'JARVIS voice assistant'; $s.Save()"
    )
    env = {**__import__("os").environ, "LNK": str(link), "TARGET": str(target), "REPO": str(REPO)}
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True)


def install(*, autostart: bool) -> list[Path]:
    links = [_folder("Programs") / NAME, _folder("Desktop") / NAME]
    if autostart:
        links.append(startup_link())
    for link in links:
        make(link)
    return links


def set_autostart(on: bool) -> None:
    link = startup_link()
    if on:
        make(link)
    elif link.exists():
        link.unlink()

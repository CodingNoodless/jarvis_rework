"""open_app: launch an app installed on this PC, by name (D65, tier 1).

Only apps in Windows' own Start-menu list (`Get-StartApps`: desktop shortcuts and Store apps)
can be opened, by their AppID through the shell's AppsFolder. Never a path, a URL or a command
from the model: the model's text only selects an entry from that list (owner, 2026-12-04).
Uninstallers, help pages and web links are left out. A name that matches several apps equally
well opens nothing and returns the choices, so JARVIS can ask.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="open_app",
    description="Open an application on the desktop.",
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Application name, e.g. 'Spotify', 'Visual Studio Code'.",
            }
        },
        "required": ["name"],
    },
)  # the eval's spec (evals/tools/starter_tools.json), unchanged

_SKIP_NAME = re.compile(
    r"\b(uninstall|documentation|on the web|website|help|readme|read me|support center"
    r"|release notes|manual|license)\b",
    re.I,
)
ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "chrome": "google chrome", "edge": "microsoft edge", "word": "word", "excel": "excel",
    "file explorer": "file explorer", "explorer": "file explorer", "terminal": "terminal",
    "settings": "settings", "calculator": "calculator", "notepad": "notepad",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class App:
    name: str
    app_id: str


def list_start_apps() -> list[App]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )  # fmt: skip
    raw = json.loads(out.stdout or "[]")
    rows = raw if isinstance(raw, list) else [raw]
    return clean([App(str(r["Name"]), str(r["AppID"])) for r in rows])  # pyright: ignore[reportUnknownArgumentType]


def clean(apps: list[App]) -> list[App]:
    """Launchable apps only, one per name."""
    seen: set[str] = set()
    out: list[App] = []
    for a in apps:
        low = a.name.strip().lower()
        if not low or low in seen or _SKIP_NAME.search(low):
            continue
        if re.match(r"^(https?|mailto|ftp):", a.app_id, re.I):
            continue  # web links are not apps
        seen.add(low)
        out.append(a)
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def match(name: str, apps: list[App]) -> tuple[App | None, list[str]]:
    """The app for a spoken name, or None and the close choices."""
    by = {_norm(a.name): a for a in apps}
    raw = _norm(name).removeprefix("the ").strip()
    if raw in by:  # "NVIDIA App" is a name, not "NVIDIA" + "app"
        return by[raw], []
    want = raw.removesuffix(" app").strip()
    want = ALIASES.get(want, want)
    if want in by:
        return by[want], []
    starts = [a for k, a in by.items() if k.startswith(want + " ") or k.startswith(want)]
    words = [a for k, a in by.items() if f" {want} " in f" {k} "]
    for group in (starts, words):
        if len(group) == 1:
            return group[0], []
        if group:
            return None, sorted(a.name for a in group)[:5]
    close = difflib.get_close_matches(want, list(by), n=3, cutoff=0.85)
    if len(close) == 1:
        return by[close[0]], []
    if close:
        return None, [by[c].name for c in close]
    # one meaningful word ("fusion 360" → "Autodesk Fusion"); several apps → ask
    for word in sorted((w for w in want.split() if len(w) >= 4 and not w.isdigit()), key=len,
                       reverse=True):  # fmt: skip
        hits = [a for k, a in by.items() if word in k.split()]
        if len(hits) == 1:
            return hits[0], []
        if hits:
            return None, sorted(a.name for a in hits)[:5]
    return None, []


def launch(app: App) -> None:
    """Open by AppID through the shell's AppsFolder: no command line is built from model text."""
    import os

    os.startfile(f"shell:AppsFolder\\{app.app_id}")  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]


class Opener:
    def __init__(
        self,
        lister: Callable[[], list[App]] = list_start_apps,
        launcher: Callable[[App], None] = launch,
    ) -> None:
        self.lister = lister
        self.launcher = launcher
        self._apps: list[App] | None = None

    async def apps(self, *, refresh: bool = False) -> list[App]:
        if self._apps is None or refresh:
            self._apps = await asyncio.to_thread(self.lister)
        return self._apps

    async def run(self, args: Mapping[str, JsonValue]) -> JsonValue:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("which app?")
        app, choices = match(name, await self.apps())
        if app is None and not choices:  # installed since the last scan?
            app, choices = match(name, await self.apps(refresh=True))
        if app is None:
            if choices:
                listed: list[JsonValue] = list(choices)
                say = f"{_count(len(choices))} apps match, sir: {_join(choices)}. Which one?"
                return {"opened": False, "choices": listed, "say": say}
            return {"opened": False, "say": f"{name} isn't installed on this PC, sir."}
        await asyncio.to_thread(self.launcher, app)
        return {"opened": app.name, "say": f"Opening {app.name}, sir."}

    async def warm(self) -> None:
        """Index the apps ahead of the first request (about 1 s of PowerShell)."""
        await self.apps()


def make_open_app(opener: Opener | None = None) -> Tool:
    o = opener or Opener()
    return Tool(SPEC, o.run, tier=1)


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _count(n: int) -> str:
    return {2: "Two", 3: "Three", 4: "Four", 5: "Five"}.get(n, str(n))

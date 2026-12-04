"""media_control: play, pause, next, previous and volume (D65; tier 1, audited).

- Play, pause and skip go to the app that owns Windows' current media session (Spotify, a
  browser, a player) through the system media-transport controls (pywinrt), so "pause" really
  pauses and never starts music. With no media session, play falls back to the media key.
- Volume uses the volume keys: all the way down, then up in Windows' 2% steps.
- "Play something specific" (play_query) needs Spotify, which the owner put off (2026-12-04).

Every result carries `say`, the line JARVIS speaks as is: the model doesn't paraphrase a media
result, so it can't claim a song is playing when it isn't (O44 false claims; D65).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Protocol

from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="media_control",
    description="Control music and media playback.",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["play", "pause", "next", "previous", "set_volume", "play_query"],
                "description": "What to do. Use play_query to play something specific.",
            },
            "query": {
                "type": "string",
                "description": "Artist, song, album or playlist for play_query.",
            },
            "volume": {
                "type": "integer",
                "minimum": 0,
                "maximum": 100,
                "description": "Volume percent for set_volume.",
            },
        },
        "required": ["action"],
    },
)  # the eval's spec (evals/tools/starter_tools.json), unchanged

VK_PLAY_PAUSE, VK_NEXT, VK_PREV = 0xB3, 0xB0, 0xB1
VK_VOL_MUTE, VK_VOL_DOWN, VK_VOL_UP = 0xAD, 0xAE, 0xAF
STEP_PERCENT = 2  # one volume-key press on Windows
KEYEVENTF_KEYUP = 0x0002
PLAYING, PAUSED = "playing", "paused"

KeySender = Callable[[int], None]


class Sessions(Protocol):
    """The current media session: its state is "playing", "paused" or None (no session)."""

    async def state(self) -> str | None: ...
    async def play(self) -> bool: ...
    async def pause(self) -> bool: ...
    async def next(self) -> bool: ...
    async def previous(self) -> bool: ...


class WinRTSessions:
    """Windows' GlobalSystemMediaTransportControlsSessionManager."""

    async def _session(self) -> object | None:
        from winrt.windows.media.control import (  # pyright: ignore[reportMissingImports, reportMissingModuleSource]  # Windows-only dependency
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        mgr = await Manager.request_async()
        return mgr.get_current_session()

    async def state(self) -> str | None:
        s: object | None = await self._session()
        if s is None:
            return None
        status = int(s.get_playback_info().playback_status)  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownArgumentType]
        return {4: PLAYING, 5: PAUSED}.get(status, PAUSED)  # 4 playing, 5 paused (WinRT enum)

    async def _do(self, name: str) -> bool:
        s = await self._session()
        if s is None:
            return False
        return bool(await getattr(s, name)())

    async def play(self) -> bool:
        return await self._do("try_play_async")

    async def pause(self) -> bool:
        return await self._do("try_pause_async")

    async def next(self) -> bool:
        return await self._do("try_skip_next_async")

    async def previous(self) -> bool:
        return await self._do("try_skip_previous_async")


def press(vk: int) -> None:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType, reportAttributeAccessIssue]
    user32.keybd_event(vk, 0, 0, 0)  # pyright: ignore[reportUnknownMemberType]
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)  # pyright: ignore[reportUnknownMemberType]


NOTHING = "Nothing is playing, sir."


def make_media(send: KeySender = press, sessions: Sessions | None = None) -> Tool:
    ses: Sessions = sessions if sessions is not None else WinRTSessions()

    async def run(args: Mapping[str, JsonValue]) -> JsonValue:
        action = str(args.get("action", ""))
        if action == "pause":
            st = await ses.state()
            if st is None:
                return {"done": False, "say": NOTHING}
            if st == PAUSED:
                return {"done": True, "say": "It's already paused, sir."}
            ok = await ses.pause()
            return {"done": ok, "say": "Paused, sir." if ok else "It wouldn't pause, sir."}
        if action == "play":
            st = await ses.state()
            if st == PLAYING:
                return {"done": True, "say": "It's already playing, sir."}
            if st is None:  # no session: the media key may wake the last player
                await asyncio.to_thread(send, VK_PLAY_PAUSE)
                return {"done": True, "say": "I've pressed play, sir; nothing was playing."}
            ok = await ses.play()
            return {"done": ok, "say": "Resuming, sir." if ok else "It wouldn't resume, sir."}
        if action in ("next", "previous"):
            if await ses.state() is None:
                return {"done": False, "say": NOTHING}
            ok = await (ses.next() if action == "next" else ses.previous())
            line = "Skipping, sir." if action == "next" else "Going back a track, sir."
            return {"done": ok, "say": line if ok else "It wouldn't skip, sir."}
        if action == "set_volume":
            raw = args.get("volume")
            if not isinstance(raw, int | float) or isinstance(raw, bool):
                raise ValueError("set_volume needs a volume from 0 to 100")
            target = max(0, min(100, round(raw)))

            def set_level() -> None:
                for _ in range(100 // STEP_PERCENT):
                    send(VK_VOL_DOWN)
                for _ in range(round(target / STEP_PERCENT)):
                    send(VK_VOL_UP)

            await asyncio.to_thread(set_level)
            return {"done": True, "say": f"Volume at {target} percent, sir."}
        if action == "play_query":
            return {"done": False, "say": "I can't play a particular song or artist yet, sir. "
                    "Play, pause, skip and volume work."}  # fmt: skip
        raise ValueError(f"unknown action {action!r}")

    return Tool(SPEC, run, tier=1)

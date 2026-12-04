"""media_control (D65): real play/pause through the media session, keys as fallback, and the
exact line to speak."""

from __future__ import annotations

from typing import Any

import pytest

from tools.media import PAUSED, PLAYING, VK_PLAY_PAUSE, VK_VOL_DOWN, VK_VOL_UP, make_media


class FakeSessions:
    def __init__(self, state: str | None) -> None:
        self.st = state
        self.calls: list[str] = []

    async def state(self) -> str | None:
        return self.st

    async def _do(self, name: str) -> bool:
        self.calls.append(name)
        return True

    async def play(self) -> bool:
        return await self._do("play")

    async def pause(self) -> bool:
        return await self._do("pause")

    async def next(self) -> bool:
        return await self._do("next")

    async def previous(self) -> bool:
        return await self._do("previous")


async def run(
    args: dict[str, Any], state: str | None = PLAYING
) -> tuple[Any, list[int], list[str]]:
    keys: list[int] = []
    ses = FakeSessions(state)
    out = await make_media(keys.append, ses).run(args)
    return out, keys, ses.calls


async def test_pause_really_pauses_and_never_starts_music() -> None:
    out, keys, calls = await run({"action": "pause"})
    assert (out["say"], calls, keys) == ("Paused, sir.", ["pause"], [])
    out, _, calls = await run({"action": "pause"}, PAUSED)
    assert (out["say"], calls) == ("It's already paused, sir.", [])
    out, keys, calls = await run({"action": "pause"}, None)
    assert (out["say"], calls, keys) == ("Nothing is playing, sir.", [], [])


async def test_play_resumes_or_falls_back_to_the_key() -> None:
    out, _, calls = await run({"action": "play"}, PAUSED)
    assert (out["say"], calls) == ("Resuming, sir.", ["play"])
    out, keys, _ = await run({"action": "play"}, None)
    assert keys == [VK_PLAY_PAUSE]
    assert "nothing was playing" in out["say"]


async def test_skip() -> None:
    out, _, calls = await run({"action": "next"})
    assert (out["say"], calls) == ("Skipping, sir.", ["next"])
    out, _, _ = await run({"action": "previous"}, None)
    assert out["say"] == "Nothing is playing, sir."


async def test_volume_goes_to_zero_then_up_in_2_percent_steps() -> None:
    out, keys, _ = await run({"action": "set_volume", "volume": 30})
    assert keys == [VK_VOL_DOWN] * 50 + [VK_VOL_UP] * 15
    assert out["say"] == "Volume at 30 percent, sir."


async def test_play_query_says_it_is_not_set_up() -> None:
    out, keys, calls = await run({"action": "play_query", "query": "Miles Davis"})
    assert (keys, calls, out["done"]) == ([], [], False)
    assert "can't play a particular" in out["say"]


async def test_bad_volume_and_tier() -> None:
    with pytest.raises(ValueError, match="volume"):
        await run({"action": "set_volume"})
    assert make_media(lambda _: None, FakeSessions(None)).tier == 1

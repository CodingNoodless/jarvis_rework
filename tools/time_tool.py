"""get_time: the current local time, or the time in an IANA zone or a city (pure, local)."""

from __future__ import annotations

import zoneinfo
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import cache

from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="get_time",
    description="Get the current local time, optionally in another timezone or city.",
    parameters={
        "type": "object",
        "properties": {
            "timezone": {
                "type": "string",
                "description": "IANA timezone or city name, e.g. 'Asia/Tokyo' or 'Tokyo'. "
                "Omit for local time.",
            }
        },
        "required": [],
    },
)


@cache
def _city_index() -> dict[str, str]:
    """'tokyo' -> 'Asia/Tokyo', 'new york' -> 'America/New_York' (last path part of each zone)."""
    out: dict[str, str] = {}
    for key in sorted(zoneinfo.available_timezones()):
        city = key.rsplit("/", 1)[-1].replace("_", " ").lower()
        out.setdefault(city, key)
    return out


ALIASES = {"london": "Europe/London", "uk": "Europe/London", "utc": "UTC", "gmt": "Etc/GMT",
           "india": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata",
           "bangalore": "Asia/Kolkata", "san francisco": "America/Los_Angeles",
           "la": "America/Los_Angeles", "nyc": "America/New_York", "beijing": "Asia/Shanghai",
           "washington": "America/New_York", "sydney": "Australia/Sydney"}  # fmt: skip


def resolve_zone(name: str) -> zoneinfo.ZoneInfo:
    n = name.strip()
    if n in zoneinfo.available_timezones():
        return zoneinfo.ZoneInfo(n)
    low = n.lower().removesuffix(" time").strip()
    key = ALIASES.get(low) or _city_index().get(low)
    if key is None:
        raise ValueError(f"unknown timezone or city: {name}")
    return zoneinfo.ZoneInfo(key)


def make_get_time(now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> Tool:
    async def run(args: Mapping[str, JsonValue]) -> JsonValue:
        t = now()
        tz = args.get("timezone")
        if isinstance(tz, str) and tz.strip():
            t = t.astimezone(resolve_zone(tz))
        return {
            "time": t.strftime("%H:%M"),
            "date": f"{t:%A} {t.day} {t:%B %Y}",
            "timezone": str(t.tzinfo) if isinstance(tz, str) and tz.strip() else (t.tzname() or ""),
            "utc_offset": t.strftime("%z"),
        }

    return Tool(SPEC, run)

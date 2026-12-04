"""get_weather (D65) against a fake Open-Meteo."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tools.weather import Weather

NE = {"name": "Fremont", "admin1": "Nebraska", "country_code": "US"}
CA = {"name": "Fremont", "admin1": "California", "country_code": "US"}
GEO = {"results": [{**NE, "latitude": 41.4, "longitude": -96.5},
                   {**CA, "latitude": 37.5, "longitude": -122.0}]}  # fmt: skip
DAYS = ["2026-12-04", "2026-12-05", "2026-12-06"]
FORECAST = {
    "current": {"temperature_2m": 58.4, "apparent_temperature": 56.1, "relative_humidity_2m": 70,
                "weather_code": 2, "wind_speed_10m": 6.2, "precipitation": 0},
    "daily": {"time": DAYS, "weather_code": [2, 61, 0], "temperature_2m_max": [61.2, 57.0, 60.0],
              "temperature_2m_min": [44.6, 46.0, 41.0],
              "precipitation_probability_max": [5, 80, 0]},
    "hourly": {"time": [f"2026-12-04T{h:02d}:00" for h in range(24)]
               + [f"2026-12-05T{h:02d}:00" for h in range(24)],
               "temperature_2m": [50.0] * 18 + [48.0, 47.0, 46.0, 45.0, 44.0, 43.0] + [42.0] * 24,
               "precipitation_probability": [0] * 48, "weather_code": [0] * 48},
}  # fmt: skip


def client(seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if "geocoding" in req.url.host:
            return httpx.Response(200, json=GEO)
        return httpx.Response(200, json=FORECAST)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_home_now_picks_the_right_fremont_in_fahrenheit() -> None:
    seen: list[httpx.Request] = []
    w = Weather("Fremont, CA", client(seen))
    out: Any = await w.run({"location": "here"})
    assert out["place"] == "Fremont, California, US"
    assert out["now"]["temperature"] == 58
    assert out["now"]["conditions"] == "partly cloudy"
    assert out["units"]["temperature"] == "°F"
    assert seen[-1].url.params["latitude"] == "37.5"
    assert seen[-1].url.params["temperature_unit"] == "fahrenheit"


async def test_tomorrow_tonight_week_and_cache() -> None:
    seen: list[httpx.Request] = []
    w = Weather("Fremont, CA", client(seen))
    t: Any = await w.run({"location": "Fremont, CA", "when": "tomorrow"})
    assert t["tomorrow"]["conditions"] == "light rain"
    assert t["tomorrow"]["chance_of_rain_percent"] == 80
    n: Any = await w.run({"location": "Fremont, CA", "when": "tonight"})
    assert n["tonight"]["low"] == 42
    wk: Any = await w.run({"location": "Fremont, CA", "when": "this_week"})
    assert len(wk["days"]) == 3
    assert sum("geocoding" in r.url.host for r in seen) == 1  # geocoded once


async def test_here_without_a_home_asks() -> None:
    w = Weather("", client([]))
    with pytest.raises(ValueError, match="ask which city"):
        await w.run({"location": "here"})

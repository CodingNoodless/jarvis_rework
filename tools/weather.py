"""get_weather: current conditions or a forecast from Open-Meteo (keyless, D65).

Open-Meteo's free API is for non-commercial use, under 10,000 calls a day; its data is CC BY 4.0
(open-meteo.com). Places are geocoded with Open-Meteo's geocoding API; "here", or no place,
means JARVIS_HOME_LOCATION. US places get °F and mph, everywhere else °C and km/h.

One long-lived HTTP client (a new client costs ~300 ms on Windows). Geocoding is cached.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="get_weather",
    description="Get current weather or a forecast for a location.",
    parameters={
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "City or place name. Use 'here' for the user's current location.",
            },
            "when": {
                "type": "string",
                "enum": ["now", "today", "tonight", "tomorrow", "this_week"],
                "description": "Time frame. Default 'now'.",
            },
        },
        "required": ["location"],
    },
)  # the eval's spec (evals/tools/starter_tools.json), unchanged

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HERE = {"", "here", "home", "my location", "current location", "my area", "outside"}

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}  # fmt: skip

# WMO weather interpretation codes (Open-Meteo docs)
WMO = {
    0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog",
    48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "heavy freezing drizzle", 61: "light rain", 63: "rain",
    65: "heavy rain", 66: "freezing rain", 67: "heavy freezing rain", 71: "light snow",
    73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
    82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
    96: "thunderstorm with hail", 99: "thunderstorm with heavy hail",
}  # fmt: skip


class Weather:
    def __init__(self, home: str = "", client: httpx.AsyncClient | None = None) -> None:
        self.home = home.strip()
        self.client = client or httpx.AsyncClient(timeout=8.0)
        self._geo: dict[str, dict[str, Any]] = {}

    async def geocode(self, place: str) -> dict[str, Any]:
        key = place.strip().lower()
        if key in self._geo:
            return self._geo[key]
        name, _, qual = (p.strip() for p in place.partition(","))
        r = await self.client.get(GEO_URL, params={"name": name, "count": 10, "language": "en",
                                                   "format": "json"})  # fmt: skip
        r.raise_for_status()
        hits: list[dict[str, Any]] = r.json().get("results") or []
        if not hits:
            raise ValueError(f"no place called {place!r}")
        best = hits[0]
        if qual:
            q = qual.lower()
            state = US_STATES.get(qual.upper(), "").lower()
            for h in hits:
                fields = {str(h.get(k, "")).lower() for k in ("admin1", "country", "country_code")}
                if q in fields or (state and state in fields):
                    best = h
                    break
        self._geo[key] = best
        return best

    async def run(self, args: Mapping[str, JsonValue]) -> JsonValue:
        place = str(args.get("location") or "").strip()
        when = str(args.get("when") or "now")
        if place.lower() in HERE:
            if not self.home:
                raise ValueError("no home location set (JARVIS_HOME_LOCATION); ask which city")
            place = self.home
        g = await self.geocode(place)
        us = g.get("country_code") == "US"
        params: dict[str, Any] = {
            "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto",
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                       "wind_speed_10m,precipitation",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max",
            "forecast_days": 7,
            "temperature_unit": "fahrenheit" if us else "celsius",
            "wind_speed_unit": "mph" if us else "kmh",
        }  # fmt: skip
        r = await self.client.get(FORECAST_URL, params=params)
        r.raise_for_status()
        return shape(r.json(), g, when, us)


def _place(g: Mapping[str, Any]) -> str:
    parts = [g.get("name"), g.get("admin1"), g.get("country_code")]
    return ", ".join(str(p) for p in parts if p)


def _day(d: Mapping[str, Any], i: int) -> dict[str, Any]:
    return {
        "date": d["time"][i],
        "conditions": WMO.get(int(d["weather_code"][i]), "unknown"),
        "high": round(d["temperature_2m_max"][i]),
        "low": round(d["temperature_2m_min"][i]),
        "chance_of_rain_percent": d["precipitation_probability_max"][i],
    }


def shape(data: Mapping[str, Any], g: Mapping[str, Any], when: str, us: bool) -> JsonValue:
    """The forecast trimmed to what a spoken answer needs."""
    unit = "°F" if us else "°C"
    out: dict[str, Any] = {"place": _place(g), "units": {"temperature": unit,
                           "wind": "mph" if us else "km/h"}}  # fmt: skip
    daily = data["daily"]
    if when in ("now", "today"):
        c = data["current"]
        out["now"] = {
            "conditions": WMO.get(int(c["weather_code"]), "unknown"),
            "temperature": round(c["temperature_2m"]),
            "feels_like": round(c["apparent_temperature"]),
            "humidity_percent": c["relative_humidity_2m"],
            "wind": round(c["wind_speed_10m"]),
        }
        out["today"] = _day(daily, 0)
    elif when == "tonight":
        h = data["hourly"]
        today = daily["time"][0]
        idx = [i for i, t in enumerate(h["time"]) if t.startswith(today) and int(t[11:13]) >= 18]
        idx += [i for i, t in enumerate(h["time"]) if t[:10] > today and int(t[11:13]) < 6][:6]
        if idx:
            temps = [h["temperature_2m"][i] for i in idx]
            codes = [int(h["weather_code"][i]) for i in idx]
            out["tonight"] = {
                "conditions": WMO.get(max(set(codes), key=codes.count), "unknown"),
                "low": round(min(temps)), "high": round(max(temps)),
                "chance_of_rain_percent": max(h["precipitation_probability"][i] or 0 for i in idx),
            }  # fmt: skip
    elif when == "tomorrow":
        out["tomorrow"] = _day(daily, 1)
    else:  # this_week
        out["days"] = [_day(daily, i) for i in range(len(daily["time"]))]
    out["source"] = "Open-Meteo"
    return out


def make_weather(home: str = "", client: httpx.AsyncClient | None = None) -> Tool:
    w = Weather(home, client)
    return Tool(SPEC, w.run)

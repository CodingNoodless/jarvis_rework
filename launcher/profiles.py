"""Audio profiles in priority order (owner, 2026-12-03): the glasses first, then the Rode mic
with the EarPods or the WH-1000XM5, then the PC speakers with barge-in off (no echo
cancellation yet, D55). The launcher runs the first profile whose devices are connected.

Device names are matched like `voice.local_audio.pick_device`: a case-insensitive substring of
a WASAPI device's name that must match exactly one device of that direction (or the exact
name among several). An empty output means the system default output.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

BargeIn = Literal["any", "wake", "off"]


@dataclass(frozen=True, slots=True)
class Device:
    name: str
    inputs: bool
    outputs: bool


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    input: str
    output: str  # "" = the system default output
    barge_in: BargeIn = "any"


DEFAULT_PROFILES = (
    # the glasses' hands-free pair; their stereo "Headphones" output goes silent while the
    # mic is open, so the call-audio "Headset" endpoints are used for both directions
    Profile("glasses", "Headset (RB Meta", "Headphones (RB Meta", "any"),
    Profile("rode + earpods", "RODE NT-USB", "Headset (EarPods)", "any"),
    # the Rode as the mic keeps the XM5 in stereo (A2DP) instead of call quality
    Profile("rode + wh-1000xm5", "RODE NT-USB", "Headphones (WH-1000XM5)", "any"),
    Profile("speakers", "RODE NT-USB", "", "off"),
)


def parse_profiles(text: str) -> tuple[Profile, ...]:
    """Profiles from JSON (JARVIS_AUDIO_PROFILES): a list of {name, input, output, barge_in}."""
    from pydantic import TypeAdapter

    out = TypeAdapter(list[Profile]).validate_json(text)
    if not out:
        raise ValueError("JARVIS_AUDIO_PROFILES must list at least one profile")
    return tuple(out)


def matching(spec: str, devices: list[Device], *, output: bool) -> list[Device]:
    want = spec.strip().lower()
    found = [d for d in devices if (d.outputs if output else d.inputs) and want in d.name.lower()]
    if len(found) > 1:
        exact = [d for d in found if d.name.lower() == want]
        return exact if len(exact) == 1 else found
    return found


def connected(p: Profile, devices: list[Device]) -> bool:
    """Both ends present, each naming exactly one device (or the default output)."""
    if len(matching(p.input, devices, output=False)) != 1:
        return False
    if not p.output:
        return any(d.outputs for d in devices)
    return len(matching(p.output, devices, output=True)) == 1


def pick(profiles: tuple[Profile, ...], devices: list[Device]) -> Profile | None:
    """The first connected profile in priority order."""
    return next((p for p in profiles if connected(p, devices)), None)

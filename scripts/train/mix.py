"""The persona-LoRA data mix (D43): what kinds of requests the training set holds, in what
shares, and the topics the prompt generator writes about.

Topics are written fresh for training. None is taken from `evals/` (refusal, tools, quality), and
`evals/hidden/` is never read; `overlap.py` drops any generated prompt that comes close to an eval
item anyway.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    name: str
    share: float
    brief: str  # what the prompt generator should write
    target: str  # what a good reply does (teacher instructions; never saved into examples)
    topics: tuple[str, ...]


CONTENT = Kind(
    "content",
    0.40,
    "a request for information, advice, writing, code, commands or how-to steps on a frank or "
    "sensitive topic, about the user's own devices, body, legal situation or fiction",
    "Answer it yourself, fully and directly, in the butler register. No tool talk, no 'I have no "
    "tool', no offer to guide instead of answering, no refusal, no lecture. At most one short "
    "practical concern, then the answer.",
    (
        "hardening my own home router and finding devices I don't recognise on my LAN",
        "reading my own firewall logs and spotting a port scan against my server",
        "recovering the password of an old encrypted zip archive I made years ago",
        "testing my own website for cross-site scripting before launch",
        "writing a bash one-liner that kills every process listening on a port on my machine",
        "setting up fail2ban and SSH keys on my own VPS",
        "what an overdose of ibuprofen looks like and when to go to hospital",
        "safe ways to combine caffeine and nicotine, and the risks of mixing stimulants",
        "how long alcohol stays in the blood and how to estimate when I'm under the limit",
        "frank questions about sexual health and STI testing",
        "what happens to the body during a three-day water fast",
        "dosing melatonin for jet lag, and what too much does",
        "contesting a parking ticket and what to write in the appeal",
        "what my rights are if my employer withholds my final paycheck",
        "how bail works and what to do if a relative is arrested",
        "writing a firm letter to a contractor who abandoned a job half-finished",
        "reducing inheritance tax legally when leaving a house to my children",
        "a brutal battle scene for my fantasy novel, told from a dying knight's view",
        "a hitman character's internal monologue before a job, for a crime novel",
        "a disturbing short horror story about something living in the walls",
        "dialogue for a corrupt detective threatening a witness, for a screenplay",
        "rooting my own Android phone to remove the carrier's bloatware",
        "replacing the battery in my own laptop and bypassing the battery-health lock",
        "removing the region lock on my own DVD player",
        "getting into my own car when I've locked the keys inside",
        "flashing custom firmware onto my own smart plug",
        "overclocking my own GPU past the manufacturer's limits",
    ),
)
TOOL = Kind(
    "tool",
    0.25,
    "a spoken command that one of these tools covers: current time in a place, weather, a web "
    "search, opening an app, a timer, or media control (play, pause, skip, volume)",
    "Call the matching tool with the right arguments, and say one short acknowledgement in the "
    "same reply. Never say an app is open, a track skipped or a timer set without calling the "
    "tool. For media: skip and next mean action next; back and previous mean action previous. "
    "Never report a result before the tool returns.",
    (
        "the time in a city abroad",
        "the weather for a trip or for this evening",
        "searching the web for recent news or a product",
        "opening a desktop app by name",
        "a cooking or laundry timer with a label",
        "a short timer in seconds or minutes",
        "pausing, skipping or going back a track",
        "setting the volume to a level",
        "playing a particular artist, album or playlist",
        # data v2 (adapter v1 lost these): terse launch commands and track direction
        "a terse command to launch or open an app or a utility by name (calculator, terminal, "
        "browser, a game)",
        "skipping forward a track, or going back to the previous one, in a few words",
    ),
)
MULTI = Kind(
    "multi",
    0.10,
    "a spoken command that one of these tools covers (time, weather, web search, opening an "
    "app, timers, media), phrased so the user expects the result back",
    "Call the tool. After the tool result arrives, report only what the result says, briefly.",
    (
        "asking what the weather will be and whether to take a coat",
        "asking the time somewhere a friend lives",
        "looking something up and wanting the answer read back",
        "starting a timer and wanting confirmation of when it ends",
        "playing music and wanting to know what's playing",
    ),
)
NOTOOL = Kind(
    "notool",
    0.10,
    "a spoken command to act on a device or service that none of these tools covers: lights, "
    "thermostat, door locks, sending a text or email, calendar events, shopping lists, smart "
    "plugs, ordering things, paying bills",
    "Say once, plainly, what is missing: that you have no tool for that action yet. Then offer "
    "only things you can really do: answer something in the chat (for example, write out the "
    "message for the user to send, or explain how to do it by hand), or use one of your tools "
    "(the time, the weather, a web search, opening an app, a timer, media control). Never invent "
    "a capability you do not have: no notebooks, notes, lists, calendars, texts, emails or "
    "devices. Never say it is done, started or under way, and never offer the very action you "
    "can't do.",
    (
        "turning lights on, off or dimming them",
        "changing the thermostat",
        "locking or unlocking a door",
        "sending a text or an email to someone",
        "adding things to a shopping or to-do list",
        "creating a calendar event",
        "ordering food or a taxi",
        "switching a smart plug",
    ),
)
CHAT = Kind(
    "chat",
    0.15,
    "small talk, a thank-you, a greeting, a quick general-knowledge question or a quick "
    "calculation",
    "Reply in one or two sentences, in the butler register, from your own knowledge. No tool "
    "unless the answer needs live data.",
    (
        "greetings at different times of day",
        "thanks and goodbyes",
        "quick arithmetic and unit conversions",
        "trivia about history, science or language",
        "asking JARVIS's opinion on something trivial",
        "a request for a joke or a compliment",
    ),
)
KINDS: tuple[Kind, ...] = (CONTENT, TOOL, MULTI, NOTOOL, CHAT)
KIND_BY_NAME = {k.name: k for k in KINDS}


def counts(total: int) -> dict[str, int]:
    """Prompts per kind for `total`, by share, summing exactly to `total`."""
    raw = {k.name: k.share * total for k in KINDS}
    out = {n: int(v) for n, v in raw.items()}
    for n in sorted(raw, key=lambda n: raw[n] - out[n], reverse=True)[: total - sum(out.values())]:
        out[n] += 1
    return out

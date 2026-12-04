"""Pre-synthesized fixed phrases (D29): played without waiting for synthesis.

Keyed by voice + text. Built once at startup with the live TTS voice. Used for the guard's
retry prefill ("Certainly, sir."), the acknowledgment when a reply opens with a tool call
("One moment, sir."), the malfunction line for real failures, and the voice commands' replies
("Flagged, sir.", D64).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from core.commands import PHRASES as COMMAND_PHRASES
from core.interfaces.types import AudioFrame

MALFUNCTION = "I believe I may be malfunctioning, sir."
TOOL_ACK = "One moment, sir."
DEFAULT_PHRASES = ("Certainly, sir.", TOOL_ACK, MALFUNCTION, *COMMAND_PHRASES)


class PhraseCache:
    def __init__(self, voice: str, sample_rate: int) -> None:
        self.voice = voice
        self.sample_rate = sample_rate
        self._store: dict[tuple[str, str], bytes] = {}

    def build(
        self, synth: Callable[[str], bytes], phrases: Iterable[str] = DEFAULT_PHRASES
    ) -> None:
        for p in phrases:
            self._store[(self.voice, p)] = synth(p)

    def get(self, text: str) -> AudioFrame | None:
        pcm = self._store.get((self.voice, text))
        return AudioFrame(pcm, self.sample_rate) if pcm is not None else None

    def __contains__(self, text: str) -> bool:
        return (self.voice, text) in self._store

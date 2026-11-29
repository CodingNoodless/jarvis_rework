"""Pure helpers: summary stats, speakable-clause detection, WER text normalization, latency math."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from scripts.bench.config import EOS_BUDGET_MS, TOTAL_BUDGET_MS, TRANSPORT_BUDGET_MS


def median(xs: Sequence[float]) -> float:
    if not xs:
        raise ValueError("median of empty sequence")
    s = sorted(xs)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def p90(xs: Sequence[float]) -> float:
    """Nearest-rank 90th percentile."""
    if not xs:
        raise ValueError("p90 of empty sequence")
    s = sorted(xs)
    return s[max(0, math.ceil(0.9 * len(s)) - 1)]


def summarize(xs: Sequence[float]) -> dict[str, float]:
    return {"median": median(xs), "p90": p90(xs), "min": min(xs), "max": max(xs), "n": len(xs)}


_CLAUSE_END = re.compile(r"[.!?;:,—](\s|$)")
MIN_CLAUSE_WORDS = 3
MAX_WORDS_BEFORE_SPEAKING = 6


def is_speakable(text: str) -> bool:
    """True once streamed text holds enough for TTS to start: a clause boundary after at least
    3 words, or 6 words with no boundary yet."""
    words = text.split()
    if len(words) >= MAX_WORDS_BEFORE_SPEAKING:
        return True
    return len(words) >= MIN_CLAUSE_WORDS and _CLAUSE_END.search(text) is not None


_THINK = re.compile(r"<think>.*?(</think>|$)", re.S)


def strip_think(text: str) -> str:
    return _THINK.sub("", text).strip()


_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
    "fifteen": "15", "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50",
}  # fmt: skip
_PUNCT = re.compile(r"[^\w\s]")


def normalize_for_wer(text: str) -> str:
    """Lowercase, drop punctuation, map small number words to digits, collapse spaces."""
    t = text.lower().replace("-", " ").replace("%", " percent ")
    t = _PUNCT.sub(" ", t)
    words = [_NUMBER_WORDS.get(w, w) for w in t.split()]
    return " ".join(words)


SPILL_VRAM_HEADROOM_MIB = 250.0
SPILL_SLOWDOWN_RATIO = 1.5


def spill_reasons(
    *,
    vram_peak_mib: float | None,
    vram_total_mib: float | None,
    ttft_ms: float | None,
    solo_ttft_ms: float | None,
    stt_ms: float | None,
    solo_stt_ms: float | None,
) -> list[str]:
    """Signs that co-loaded models overflowed VRAM. Windows spills into shared system RAM
    silently, so the symptom is a slowdown versus running alone, not an out-of-memory error."""
    reasons: list[str] = []
    if (
        vram_peak_mib
        and vram_total_mib
        and vram_peak_mib >= vram_total_mib - SPILL_VRAM_HEADROOM_MIB
    ):
        reasons.append(f"VRAM peak within {SPILL_VRAM_HEADROOM_MIB:.0f} MiB of total")
    if ttft_ms and solo_ttft_ms and ttft_ms > SPILL_SLOWDOWN_RATIO * solo_ttft_ms:
        reasons.append(f"first token {ttft_ms / solo_ttft_ms:.1f}x slower than solo")
    if stt_ms and solo_stt_ms and stt_ms > SPILL_SLOWDOWN_RATIO * solo_stt_ms:
        reasons.append(f"STT {stt_ms / solo_stt_ms:.1f}x slower than solo")
    return reasons


@dataclass(frozen=True)
class E2EEstimate:
    eos_ms: float
    stt_final_ms: float
    first_token_ms: float
    first_clause_ms: float
    tts_first_chunk_ms: float
    transport_ms: float

    @property
    def strict_total_ms(self) -> float:
        """Budget-table definition: first token, as in 'router + first token'."""
        return (
            self.eos_ms
            + self.stt_final_ms
            + self.first_token_ms
            + self.tts_first_chunk_ms
            + self.transport_ms
        )

    @property
    def realistic_total_ms(self) -> float:
        """What the gate measures: TTS needs a speakable clause, not one token."""
        return (
            self.eos_ms
            + self.stt_final_ms
            + self.first_clause_ms
            + self.tts_first_chunk_ms
            + self.transport_ms
        )

    @property
    def fits_budget(self) -> bool:
        return self.realistic_total_ms <= TOTAL_BUDGET_MS

    def to_dict(self) -> dict[str, float | bool]:
        return {
            **asdict(self),
            "strict_total_ms": self.strict_total_ms,
            "realistic_total_ms": self.realistic_total_ms,
            "fits_budget": self.fits_budget,
        }


def estimate_e2e(
    stt_final_ms: float,
    first_token_ms: float,
    first_clause_ms: float,
    tts_first_chunk_ms: float,
    eos_ms: float = EOS_BUDGET_MS,
    transport_ms: float = TRANSPORT_BUDGET_MS,
) -> E2EEstimate:
    return E2EEstimate(
        eos_ms=eos_ms,
        stt_final_ms=stt_final_ms,
        first_token_ms=first_token_ms,
        first_clause_ms=first_clause_ms,
        tts_first_chunk_ms=tts_first_chunk_ms,
        transport_ms=transport_ms,
    )

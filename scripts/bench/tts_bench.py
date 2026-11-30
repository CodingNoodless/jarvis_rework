"""Kokoro TTS on CPU: time to first audio chunk; also synthesizes clips for smoke tests."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import numpy as np

from scripts.bench.audio import SAMPLE_RATE, Audio, Clip, resample, write_wav
from scripts.bench.metrics import summarize

TTS_TEXTS = {
    "ack": "Right away, sir.",
    "reply": "The lab lights are dimmed and the print has started, sir. "
    "It should finish in about two hours.",
}


def load_kokoro(model: Path, voices: Path) -> Any:
    from kokoro_onnx import Kokoro

    return Kokoro(str(model), str(voices))


async def _first_chunk_ms(kokoro: Any, text: str, voice: str, lang: str) -> float:
    t0 = time.perf_counter()
    stream = kokoro.create_stream(text, voice=voice, speed=1.0, lang=lang)
    async for _samples, _sr in stream:
        ms = (time.perf_counter() - t0) * 1000
        await stream.aclose()
        return ms
    raise RuntimeError("Kokoro produced no audio")


def bench_tts_variant(
    variant_id: str, model: Path, voices: Path, voice: str, lang: str, reps: int = 10
) -> dict[str, Any]:
    t0 = time.perf_counter()
    kokoro = load_kokoro(model, voices)
    load_s = time.perf_counter() - t0
    asyncio.run(_first_chunk_ms(kokoro, "Warming up.", voice, lang))
    out: dict[str, Any] = {"id": variant_id, "load_s": load_s, "voice": voice}
    for key, text in TTS_TEXTS.items():
        runs = [asyncio.run(_first_chunk_ms(kokoro, text, voice, lang)) for _ in range(reps)]
        out[key] = {"text": text, "first_chunk_ms": summarize(runs)}
    # Lead-chunk split: synthesize the reply's first 2-4 words as their own chunk, so audio can
    # start before the rest of the sentence is synthesized.
    out["lead"] = {}
    for k in LEAD_WORDS:
        text = lead_text(TTS_TEXTS["reply"], k)
        runs = [asyncio.run(_first_chunk_ms(kokoro, text, voice, lang)) for _ in range(reps)]
        out["lead"][str(k)] = {"text": text, "first_chunk_ms": summarize(runs)}
    return out


LEAD_WORDS = (2, 3, 4)


def lead_text(text: str, k: int) -> str:
    """The first `k` words of `text`, without trailing punctuation."""
    return " ".join(text.split()[:k]).rstrip(",.;:!?")


def synthesize_clips(
    model: Path, voices: Path, voice: str, lang: str, clips: list[Clip], root: Path
) -> list[tuple[Clip, Path]]:
    """Synthetic STT clips (smoke tests only: optimistic WER). Written under `root`."""
    kokoro = load_kokoro(model, voices)
    out: list[tuple[Clip, Path]] = []
    for clip in clips:
        samples, sr = kokoro.create(clip.text, voice=voice, speed=1.0, lang=lang)
        audio: Audio = resample(np.asarray(samples, dtype=np.float32), int(sr), SAMPLE_RATE)
        pad = np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)
        path = clip.path(root)
        write_wav(path, np.concatenate([pad, audio, pad]))
        out.append((clip, path))
    return out

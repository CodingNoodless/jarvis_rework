"""STT: latency from end of audio to final transcript, and WER, per clip tag."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

from scripts.bench.audio import Audio, Clip, read_wav
from scripts.bench.config import STTCandidate
from scripts.bench.metrics import normalize_for_wer, summarize
from scripts.bench.sampler import MemorySampler

_dll_dirs: list[Any] = []


def add_cuda_dlls(llama_bin: Path) -> None:
    """ctranslate2 bundles cuDNN but needs cuBLAS 12; reuse the DLLs shipped with llama.cpp."""
    if sys.platform == "win32" and llama_bin.exists() and not _dll_dirs:
        _dll_dirs.append(os.add_dll_directory(str(llama_bin)))
        os.environ["PATH"] = f"{llama_bin}{os.pathsep}{os.environ.get('PATH', '')}"


def load_whisper(model_dir: Path, compute_type: str) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(str(model_dir), device="cuda", compute_type=compute_type)


def transcribe(model: Any, audio: Audio) -> tuple[str, float]:
    """Utterance-final transcription (audio already ended). Returns (text, ms)."""
    t0 = time.perf_counter()
    segments, _ = model.transcribe(
        audio,
        language="en",
        beam_size=1,
        without_timestamps=True,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    text = "".join(s.text for s in segments).strip()
    return text, (time.perf_counter() - t0) * 1000


def corpus_wer(refs: list[str], hyps: list[str]) -> float:
    import jiwer

    return float(
        jiwer.wer([normalize_for_wer(r) for r in refs], [normalize_for_wer(h) for h in hyps])
    )


def bench_stt_model(
    model_dir: Path, cand: STTCandidate, clips: list[tuple[Clip, Path]], reps: int = 5
) -> dict[str, Any]:
    with MemorySampler() as sampler:
        t0 = time.perf_counter()
        model = load_whisper(model_dir, cand.compute_type)
        load_s = time.perf_counter() - t0
        audios = {c.id: read_wav(p) for c, p in clips}
        transcribe(model, next(iter(audios.values())))  # warm-up
        per_clip: list[dict[str, Any]] = []
        for clip, _ in clips:
            runs = [transcribe(model, audios[clip.id]) for _ in range(reps)]
            per_clip.append(
                {
                    "id": clip.id,
                    "tag": clip.tag,
                    "ref": clip.text,
                    "hyp": runs[0][0],
                    "audio_s": len(audios[clip.id]) / 16_000,
                    "latency_ms": summarize([ms for _, ms in runs]),
                }
            )
    del model
    by_tag: dict[str, Any] = {}
    for tag in sorted({c["tag"] for c in per_clip}):
        rows = [c for c in per_clip if c["tag"] == tag]
        by_tag[tag] = {
            "n": len(rows),
            "wer": corpus_wer([r["ref"] for r in rows], [r["hyp"] for r in rows]),
            "latency_ms": summarize([r["latency_ms"]["median"] for r in rows]),
        }
    return {
        "id": cand.id,
        "compute_type": cand.compute_type,
        "load_s": load_s,
        "by_tag": by_tag,
        "clips": per_clip,
        "memory": sampler.stats.to_dict(),
    }

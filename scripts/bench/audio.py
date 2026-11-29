"""Audio helpers shared by the STT bench, synthetic clips and the recorder."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from scripts.bench.config import EVALS_DIR

STT_MANIFEST = EVALS_DIR / "fixtures" / "stt" / "manifest.json"
SAMPLE_RATE = 16_000

Audio = npt.NDArray[np.float32]


@dataclass(frozen=True)
class Clip:
    id: str
    tag: str
    text: str

    def path(self, clips_root: Path) -> Path:
        return clips_root / self.tag / f"{self.id}.wav"


def load_manifest(path: Path = STT_MANIFEST) -> list[Clip]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return [Clip(c["id"], c["tag"], c["text"]) for c in data["clips"]]


def resample(audio: Audio, sr_in: int, sr_out: int = SAMPLE_RATE) -> Audio:
    """Linear-interpolation resampler; adequate for speech benchmarks, not for production."""
    if sr_in == sr_out:
        return audio
    n_out = round(len(audio) * sr_out / sr_in)
    x_old = np.linspace(0.0, 1.0, num=len(audio), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def trim_silence(audio: Audio, sr: int, threshold: float = 0.02, pad_s: float = 0.3) -> Audio:
    """Trim leading/trailing audio quieter than `threshold` (peak-normalized), keeping a pad."""
    if audio.size == 0:
        return audio
    peak = float(np.max(np.abs(audio))) or 1.0
    loud = np.nonzero(np.abs(audio) / peak > threshold)[0]
    if loud.size == 0:
        return audio
    pad = int(pad_s * sr)
    return audio[max(0, int(loud[0]) - pad) : min(len(audio), int(loud[-1]) + pad)]


def read_wav(path: Path) -> Audio:
    import soundfile as sf

    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono: Audio = data.mean(axis=1).astype(np.float32)
    return resample(mono, int(sr))


def write_wav(path: Path, audio: Audio, sr: int = SAMPLE_RATE) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), audio, sr, subtype="PCM_16")

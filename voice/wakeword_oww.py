"""openWakeWord (ONNX on CPU, D20) behind the WakeWord interface.

v0 uses the pretrained "hey jarvis" model (D55); the custom "Jarvis" model is O43. The model
files (melspectrogram, embedding, wake word) come from the v0.5.1 release, pinned by sha256 and
kept under JARVIS_DATA_DIR, never in the repo. Audio goes in 80 ms (1,280-sample) chunks.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from core.interfaces.types import AudioFrame, WakeEvent

CHUNK = 1280  # 80 ms at 16 kHz
CHUNK_MS = 80.0
REFRACTORY_MS = 1500.0

# openWakeWord v0.5.1 release assets (github.com/dscripka/openWakeWord/releases/tag/v0.5.1).
RELEASE_URL = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
SHA256 = {
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
}


def fetch_models(dest: Path) -> None:
    """Download the pinned release files into `dest` (if missing) and check their sha256."""
    import urllib.request

    dest.mkdir(parents=True, exist_ok=True)
    for name, sha in SHA256.items():
        path = dest / name
        if not path.exists():
            urllib.request.urlretrieve(RELEASE_URL + name, path)
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got != sha:
            raise RuntimeError(f"sha256 mismatch for {path}: {got}")


class OpenWakeWord:
    def __init__(
        self, model_path: Path, threshold: float = 0.5, phrase: str = "hey jarvis"
    ) -> None:
        from openwakeword.model import Model

        if not model_path.exists():
            fetch_models(model_path.parent)
        d = model_path.parent
        self._model: Any = Model(
            wakeword_models=[str(model_path)], inference_framework="onnx",
            melspec_model_path=str(d / "melspectrogram.onnx"),
            embedding_model_path=str(d / "embedding_model.onnx"),
        )  # fmt: skip
        self._name = next(iter(self._model.models))
        self.phrase = phrase
        self.threshold = threshold
        self.last_score = 0.0
        self.reset()

    def reset(self) -> None:
        self._model.reset()
        self._buf = np.zeros(0, np.int16)
        self._buf_ts = 0.0
        self._quiet_until = 0.0

    def process(self, frame: AudioFrame) -> WakeEvent | None:
        pcm = np.frombuffer(frame.pcm, dtype=np.int16)
        if not self._buf.size:
            self._buf_ts = frame.ts_ms
        self._buf = np.concatenate([self._buf, pcm])
        event: WakeEvent | None = None
        while self._buf.size >= CHUNK:
            chunk, self._buf = self._buf[:CHUNK], self._buf[CHUNK:]
            end_ts = self._buf_ts + CHUNK_MS
            self._buf_ts = end_ts
            score = self.last_score = float(self._model.predict(chunk)[self._name])
            if score >= self.threshold and end_ts >= self._quiet_until:
                self._quiet_until = end_ts + REFRACTORY_MS
                event = WakeEvent(score, end_ts)
        return event

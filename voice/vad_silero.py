"""Silero VAD (v6, ONNX on CPU, D3) behind the VAD interface.

The model file is the one faster-whisper ships (`faster_whisper/assets/silero_vad_v6.onnx`),
pinned with it, so there is no separate download. It scores 512-sample windows (32 ms at
16 kHz) with 64 samples of context and carries its LSTM state across calls (~0.1 ms a window).

Events: SPEECH_START when a window scores >= `threshold`; SPEECH_END once windows have stayed
below `threshold - 0.15` for `end_silence_ms` (the budget's 150 ms end-of-speech stage). Event
times: START = the start of its first speech window; END = the end of the last speech window,
which is the end of speech as the VAD saw it, not the moment the event fires.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from core.interfaces.types import AudioFrame, VADEvent, VADEventKind

WINDOW = 512
CONTEXT = 64
RATE = 16000
WINDOW_MS = WINDOW * 1000 / RATE  # 32 ms


def default_model_path() -> Path:
    from faster_whisper.utils import get_assets_path

    return Path(get_assets_path()) / "silero_vad_v6.onnx"


class SileroVAD:
    frame_ms = 20

    def __init__(
        self,
        model_path: Path | None = None,
        threshold: float = 0.5,
        end_silence_ms: int = 150,
    ) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self._sess: Any = ort.InferenceSession(
            str(model_path or default_model_path()), sess_options=opts,
            providers=["CPUExecutionProvider"],
        )  # fmt: skip
        self.threshold = threshold
        self.neg_threshold = max(0.01, threshold - 0.15)
        self.end_silence_ms = end_silence_ms
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), np.float32)
        self._c = np.zeros((1, 1, 128), np.float32)
        self._context = np.zeros(CONTEXT, np.float32)
        self._buf = np.zeros(0, np.float32)
        self._buf_ts = 0.0  # time of _buf[0]
        self.speaking = False
        self._silence_ms = 0.0
        self._last_speech_end = 0.0
        self.last_prob = 0.0

    def score(self, window: np.ndarray) -> float:
        x = np.concatenate([self._context, window])[None, :]
        out, self._h, self._c = self._sess.run(None, {"input": x, "h": self._h, "c": self._c})
        self._context = window[-CONTEXT:]
        return float(np.asarray(out).reshape(-1)[0])

    def process(self, frame: AudioFrame) -> VADEvent | None:
        pcm = np.frombuffer(frame.pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if not self._buf.size:
            self._buf_ts = frame.ts_ms
        self._buf = np.concatenate([self._buf, pcm])
        event: VADEvent | None = None
        while self._buf.size >= WINDOW:
            win, self._buf = self._buf[:WINDOW], self._buf[WINDOW:]
            t0 = self._buf_ts
            self._buf_ts += WINDOW_MS
            p = self.last_prob = self.score(win)
            if not self.speaking:
                if p >= self.threshold:
                    self.speaking = True
                    self._silence_ms = 0.0
                    self._last_speech_end = t0 + WINDOW_MS
                    event = VADEvent(VADEventKind.SPEECH_START, t0)
            elif p >= self.neg_threshold:
                self._silence_ms = 0.0
                self._last_speech_end = t0 + WINDOW_MS
            else:
                self._silence_ms += WINDOW_MS
                if self._silence_ms >= self.end_silence_ms:
                    self.speaking = False
                    event = VADEvent(VADEventKind.SPEECH_END, self._last_speech_end)
        return event

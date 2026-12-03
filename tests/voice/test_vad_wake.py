"""VAD hysteresis and event times (model scores scripted); wake word on real models if present."""

from __future__ import annotations

import numpy as np
import pytest

from core.config import Settings
from core.interfaces.types import AudioFrame, VADEventKind
from voice.vad_silero import WINDOW_MS, SileroVAD


class ScriptedVAD(SileroVAD):
    """The real windowing and hysteresis, with scores from a list instead of the model."""

    def __init__(self, probs: list[float], end_silence_ms: int = 150) -> None:
        super().__init__(end_silence_ms=end_silence_ms)
        self.probs = list(probs)

    def score(self, window: np.ndarray) -> float:
        return self.probs.pop(0) if self.probs else 0.0


def frames(n_windows: int) -> list[AudioFrame]:
    """Frames of 512 samples (one window each), starting at t=1000 ms."""
    z = np.zeros(512, np.int16).tobytes()
    return [AudioFrame(z, 16000, 1, 1000 + i * WINDOW_MS) for i in range(n_windows)]


def run(vad: SileroVAD, n: int) -> list[tuple[VADEventKind, float]]:
    return [(e.kind, e.ts_ms) for f in frames(n) if (e := vad.process(f))]


def test_start_and_end_times() -> None:
    # silence, 3 speech windows, then silence: END after 150 ms (5 windows of 32 ms)
    vad = ScriptedVAD([0.1, 0.9, 0.8, 0.7, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1])
    ev = run(vad, 10)
    assert ev[0] == (VADEventKind.SPEECH_START, 1000 + WINDOW_MS)
    assert ev[1][0] is VADEventKind.SPEECH_END
    assert ev[1][1] == pytest.approx(1000 + 4 * WINDOW_MS)  # end of the last speech window
    assert len(ev) == 2


def test_short_dip_does_not_end_speech() -> None:
    vad = ScriptedVAD([0.9, 0.1, 0.1, 0.9, 0.9, *[0.0] * 6])
    ev = run(vad, 11)
    assert [k for k, _ in ev] == [VADEventKind.SPEECH_START, VADEventKind.SPEECH_END]
    assert ev[1][1] == pytest.approx(1000 + 5 * WINDOW_MS)


def test_hysteresis_keeps_speech_between_thresholds() -> None:
    vad = ScriptedVAD([0.9, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4])  # 0.4 >= 0.5 - 0.15
    assert [k for k, _ in run(vad, 7)] == [VADEventKind.SPEECH_START]


def test_odd_frame_sizes_keep_time() -> None:
    vad = ScriptedVAD([0.0, 0.9])
    z = np.zeros(320, np.int16).tobytes()  # 20 ms frames
    ev = [e for i in range(6) if (e := vad.process(AudioFrame(z, 16000, 1, 500 + 20 * i)))]
    assert ev[0].ts_ms == pytest.approx(500 + WINDOW_MS)


def test_silence_on_the_real_model_has_no_events() -> None:
    vad = SileroVAD()
    z = np.zeros(320, np.int16).tobytes()
    assert not [e for i in range(100) if (e := vad.process(AudioFrame(z, 16000, 1, 20.0 * i)))]


def test_wake_word_ignores_silence() -> None:
    s = Settings()
    path = s.data_path(s.wake_model)
    if not path.exists():
        pytest.skip("wake word model not installed (JARVIS_DATA_DIR)")
    from voice.wakeword_oww import OpenWakeWord

    ww = OpenWakeWord(path)
    z = np.zeros(320, np.int16).tobytes()
    assert not [e for i in range(200) if (e := ww.process(AudioFrame(z, 16000, 1, 20.0 * i)))]

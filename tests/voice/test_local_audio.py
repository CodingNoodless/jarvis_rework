"""LocalSpeaker / LocalMic callback logic with a fake PortAudio clock (no audio device)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from core.interfaces.types import AudioFrame
from core.telemetry import now_ms
from voice.local_audio import LocalMic, LocalSpeaker


def tinfo(latency_s: float = 0.02) -> SimpleNamespace:
    # stream clock 100 s; this buffer reaches the DAC `latency_s` later
    return SimpleNamespace(currentTime=100.0, outputBufferDacTime=100.0 + latency_s,
                           inputBufferAdcTime=100.0 - latency_s)  # fmt: skip


OK = SimpleNamespace(output_underflow=False, input_overflow=False)


def pull(spk: LocalSpeaker, frames: int = 256) -> np.ndarray:
    out = np.zeros((frames, 1), np.int16)
    spk._callback(out, frames, tinfo(), OK)
    return out[:, 0]


async def test_speaker_plays_queued_audio_and_stamps_first_sample() -> None:
    spk = LocalSpeaker(16000)
    spk._stream = object()  # pretend started
    spk.begin()
    tone = np.r_[np.zeros(100, np.int16), np.full(300, 1000, np.int16)]
    await spk.play(AudioFrame(tone.tobytes(), 16000))
    t = now_ms()
    a, b = pull(spk), pull(spk)
    assert (np.r_[a, b][:400] == tone).all()
    assert (b[144:] == 0).all()
    first = spk.first_sample_ms
    assert first is not None
    # DAC time of sample 100 = callback time + 20 ms latency + 100 samples (6.25 ms)
    assert first - t == pytest.approx(26.25, abs=5)


async def test_stop_drops_queue() -> None:
    spk = LocalSpeaker(16000)
    spk._stream = object()
    await spk.play(AudioFrame(np.full(4000, 500, np.int16).tobytes(), 16000))
    pull(spk)
    silent_at = spk.stop()
    assert silent_at >= now_ms() - 1
    assert (pull(spk) == 0).all()


async def test_drain_returns_last_sample_time() -> None:
    spk = LocalSpeaker(16000)
    spk._stream = object()
    await spk.play(AudioFrame(np.full(256, 500, np.int16).tobytes(), 16000))
    pull(spk)
    last = await asyncio.wait_for(spk.drain(), 1)
    assert last is not None
    assert now_ms() >= last - 1


async def test_mic_stamps_adc_time() -> None:
    mic = LocalMic()
    mic._loop = asyncio.get_running_loop()
    block = np.arange(320, dtype=np.int16).reshape(-1, 1)
    t = now_ms()
    mic._callback(block, 320, tinfo(0.01), OK)
    await asyncio.sleep(0)
    f = await asyncio.wait_for(mic._q.get(), 1)
    assert f.ts_ms == pytest.approx(t - 10, abs=5)
    assert np.frombuffer(f.pcm, np.int16)[5] == 5


def test_piper_leading_silence_is_trimmed() -> None:
    from voice.tts_piper import trim_leading_silence

    x = np.r_[np.zeros(5000, np.int16), np.full(1000, 2000, np.int16), np.zeros(3000, np.int16)]
    y = np.frombuffer(trim_leading_silence(x.tobytes(), 20000), np.int16)
    assert len(y) == 1000 + 3000 + 300  # 15 ms kept at 20 kHz; trailing pause kept
    silent = np.zeros(10, np.int16).tobytes()
    assert trim_leading_silence(silent, 20000) == silent

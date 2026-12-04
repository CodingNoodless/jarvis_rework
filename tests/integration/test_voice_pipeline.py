"""Integration: synthetic speech through the real VAD, wake word and STT, with the scripted LLM
and fake TTS / sink. Skipped unless the models are installed under JARVIS_DATA_DIR (local runs;
CI has no models). Real recordings stay in %JARVIS_DATA_DIR%\fixtures (D9)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

from core.config import Settings
from core.conversation import Conversation
from core.orchestrator import Orchestrator
from core.router import Router
from core.telemetry import MemorySink, Telemetry
from policy.dispatcher import Dispatcher
from tests.core.fakes import FakeTTS, ScriptedLLM
from tools.time_tool import make_get_time
from voice.loop import LoopConfig, State, VoiceLoop
from voice.sim_audio import RecordingSink, ScriptedMic

S = Settings()
NEEDED = [S.piper_voice_path(), S.data_path(S.wake_model), S.data_path(S.stt_model)]
pytestmark = pytest.mark.skipif(
    not all(p.exists() for p in NEEDED), reason="voice models not installed"
)


def synth(texts: list[str]) -> list[np.ndarray]:
    from piper import PiperVoice, SynthesisConfig
    from scipy.signal import resample_poly

    v = PiperVoice.load(str(S.piper_voice_path()))
    # no sampling noise: the same audio every run, so STT can't flip on a borderline word
    # ("Spain" was heard as "Underspine" or "stain" in about 1 run in 5)
    cfg = SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0)
    out = []
    for t in texts:
        x = np.frombuffer(
            b"".join(c.audio_int16_bytes for c in v.synthesize(t, syn_config=cfg)), np.int16
        )
        out.append(
            np.clip(
                resample_poly(x.astype(np.float32), 16000, v.config.sample_rate), -32768, 32767
            ).astype(np.int16)
        )
    return out


async def test_wake_turn_follow_up_and_idle_speech(tmp_path: Path) -> None:
    from voice.stt_whisper import WhisperSTT, add_cuda_dlls
    from voice.vad_silero import SileroVAD
    from voice.wakeword_oww import OpenWakeWord

    add_cuda_dlls(S.data_dir / "bin" / "llama.cpp" / S.llama_cpp_tag)
    clips = synth(
        [
            "The weather is nice today.",
            "Hey Jarvis, what is the capital of France?",
            "And of Spain?",
        ]
    )
    mic = ScriptedMic(clips, gap_s=2.0, lead_s=0.3)
    sink = RecordingSink(16000)
    mem = MemorySink()
    tel = Telemetry(mem)
    llm = ScriptedLLM(("Paris, sir.", ()), ("Madrid, sir.", ()))
    orch = Orchestrator(llm, FakeTTS(), sink, Dispatcher(tmp_path / "a.jsonl", [make_get_time()]),
                        Conversation("P"), Router(tel), tel)  # fmt: skip
    states: list[State] = []
    loop = VoiceLoop(mic, sink, SileroVAD(), OpenWakeWord(S.data_path(S.wake_model)),
                     WhisperSTT(S.data_path(S.stt_model)), orch, tel,
                     LoopConfig(followup_s=8.0), on_state=states.append)  # fmt: skip
    runner = asyncio.create_task(loop.run())
    await asyncio.wait_for(mic.done.wait(), 60)
    if loop.task is not None:
        await loop.task
    runner.cancel()
    users = [m.content for m in orch.conversation.messages() if m.role == "user"]
    assert len(users) == 2  # the first clip had no wake word
    assert "france" in users[0].lower()
    assert "jarvis" not in users[0].lower()  # wake phrase stripped
    assert "spain" in users[1].lower()  # follow-up: no wake word
    assert State.FOLLOW_UP in states
    names = {r["name"] for r in mem.records}
    assert {"eos", "stt_final", "gate", "llm_first_token"} <= names

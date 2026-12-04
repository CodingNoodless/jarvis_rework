"""Run the Phase 1 voice loop on this PC: `uv run python -m voice`.

    uv run python -m voice [--input NAME|INDEX] [--output NAME|INDEX] [--barge-in any|wake]
    uv run python -m voice --list-devices

Starts (or reuses) the fast model's llama-server, loads STT, VAD, wake word and TTS, warms the
cached prefix, then listens for "hey jarvis". Spans go to <data_dir>/logs/voice-YYYYMMDD.jsonl,
tool calls to <data_dir>/audit/actions.jsonl. Ctrl+C stops it.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from collections.abc import Callable
from typing import Any

from core.brief import split_names
from core.config import Settings, get_settings
from core.conversation import Conversation
from core.guard import GuardConfig
from core.interfaces.audio import AudioSink, AudioSource
from core.interfaces.types import ChatMessage, GenerationParams
from core.llm.anthropic_consultant import from_settings as make_consultant
from core.llm.openai_compat import OpenAICompatLLM
from core.orchestrator import Orchestrator
from core.router import Router
from core.services.llama_server import FastModelServer
from core.telemetry import JsonlSink, MemorySink, Telemetry, now_ms
from policy.dispatcher import Dispatcher
from tools.calculate import make_calculate
from tools.time_tool import make_get_time
from voice.local_audio import LocalMic, LocalSpeaker
from voice.loop import LoopConfig, State, VoiceLoop
from voice.phrase_cache import PhraseCache

REPO_ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent


class Tee:
    """Fan span records out to several sinks (the log file and, for benchmarks, memory)."""

    def __init__(self, *sinks: Any) -> None:
        self.sinks = sinks

    def emit(self, record: dict[str, Any]) -> None:
        for s in self.sinks:
            s.emit(record)


def list_devices() -> None:
    import sounddevice as sd

    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if "WASAPI" not in apis[d["hostapi"]]["name"]:
            continue
        kind = ("in " if d["max_input_channels"] else "") + (
            "out" if d["max_output_channels"] else ""
        )
        hfp = "  <- hands-free" if is_hands_free(d["name"]) else ""
        print(f"{i:3d}  {kind:6s}  {d['name']}{hfp}")
    print("\nA Bluetooth headset (the glasses): use its hands-free input AND output. Its stereo")
    print('"Headphones" output goes silent while the mic is open.')


def is_hands_free(name: str) -> bool:
    """Windows names a Bluetooth headset's call-audio endpoints "Headset ..." / "... Hands-Free"."""
    n = name.lower()
    return "hands-free" in n or "handsfree" in n or n.startswith("headset")


async def warm(llm: OpenAICompatLLM, persona: str, orch: Orchestrator) -> float:
    """Cache the persona + tool prefix in llama-server (the live path's first-token budget)."""
    t0 = now_ms()
    msgs = [ChatMessage(role="system", content=persona), ChatMessage(role="user", content="Hi.")]
    async for _ in llm.stream_chat(msgs, tools=orch.tools, params=GenerationParams(max_tokens=1)):
        pass
    return now_ms() - t0


async def build(
    s: Settings,
    args: argparse.Namespace,
    extra_sink: MemorySink | None = None,
    mic: AudioSource | None = None,
    speaker: Callable[[int], AudioSink] | None = None,
    on_state: Callable[[State], None] | None = None,
    on_text: Callable[[str, str], None] | None = None,
) -> tuple[VoiceLoop, Callable[[], Any]]:
    """The whole stack. `mic` / `speaker` replace the local devices (benchmarks, tests)."""
    from voice.stt_whisper import WhisperSTT, add_cuda_dlls
    from voice.tts_piper import PiperTTS
    from voice.vad_silero import SileroVAD
    from voice.wakeword_oww import OpenWakeWord

    log_sink = JsonlSink(s.data_dir / "logs")
    tel = Telemetry(Tee(log_sink, extra_sink) if extra_sink is not None else log_sink)
    server = FastModelServer(s)
    print("fast model:", s.data_path(s.fast_model).name, flush=True)
    await server.start()
    add_cuda_dlls(s.data_dir / "bin" / "llama.cpp" / s.llama_cpp_tag)
    stt = WhisperSTT(s.data_path(s.stt_model), s.stt_compute_type)
    stt.warm_up()
    tts = PiperTTS(s.piper_voice_path())
    cache = PhraseCache(tts.voice_name, tts.sample_rate)
    cache.build(tts.synth_blocking)
    vad = SileroVAD(threshold=s.vad_threshold, end_silence_ms=s.vad_end_silence_ms)
    wake = OpenWakeWord(s.data_path(s.wake_model), s.wake_threshold)
    local_mic = LocalMic(args.input or s.audio_input_device) if mic is None else None
    if speaker is None:
        local_spk = LocalSpeaker(tts.sample_rate, args.output or s.audio_output_device)
        local_spk.start()
        spk: AudioSink = local_spk
    else:
        local_spk = None
        spk = speaker(tts.sample_rate)
    source: AudioSource = local_mic if local_mic is not None else mic  # type: ignore[assignment]
    persona = (REPO_ROOT / s.persona_file).read_text(encoding="utf-8")
    llm = OpenAICompatLLM(s.llm_fast_url)
    consultant = make_consultant(s) if (s.consult_doses or s.consult_facts) else None
    print("consultant:", consultant.model if consultant else "off (dose questions get no "
          "number; facts answered locally)", flush=True)  # fmt: skip
    tools = [make_get_time(), make_calculate()]
    orch = Orchestrator(
        llm, tts, spk, Dispatcher(s.data_dir / "audit" / "actions.jsonl", tools),
        Conversation(persona),
        Router(tel, consult_doses=s.consult_doses, consult_facts=s.consult_facts),
        tel,
        guard=GuardConfig(opening_tokens=s.guard_opening_tokens, actions=s.guard_actions),
        params=GenerationParams(max_tokens=s.reply_max_tokens, temperature=s.reply_temperature),
        cached=cache.get,
        consultant=consultant,
        consult_names=split_names(s.consultant_strip_names),
        consult_cap_usd=min(s.consult_turn_cap_usd, s.consultant_task_cap_usd),
    )  # fmt: skip
    print(f"prefix cached in {await warm(llm, persona, orch):.0f} ms", flush=True)
    loop = VoiceLoop(
        source, spk, vad, wake, stt, orch, tel,
        LoopConfig(followup_s=s.followup_s, barge_in=args.barge_in),
        on_state=on_state, on_text=on_text,
    )  # fmt: skip

    async def close() -> None:
        if local_mic is not None:
            local_mic.close()
        if local_spk is not None:
            local_spk.close()
        await llm.aclose()
        server.stop()
        log_sink.close()

    if local_mic is not None and local_spk is not None:
        local_mic.start()
        print(f"mic: {local_mic.device_name()}   speaker: {local_spk.device_name()}", flush=True)
    return loop, close


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--input", help="mic: WASAPI device name substring or index")
    ap.add_argument("--output", help="speaker: WASAPI device name substring or index")
    ap.add_argument(
        "--barge-in", choices=("any", "wake"), default="any",
        help="any: speech interrupts (headset, glasses); wake: only the wake word (speakers)",
    )  # fmt: skip
    return ap


async def amain(args: argparse.Namespace) -> int:
    s = get_settings()

    def state(st: State) -> None:
        print(f"[{st.value}]", flush=True)

    def text(who: str, t: str) -> None:
        print(f"{who:>6}: {t}", flush=True)

    loop, close = await build(s, args, on_state=state, on_text=text)
    print('Say "hey jarvis". Ctrl+C to stop.', flush=True)
    try:
        await loop.run()
    finally:
        await loop._cancel_turn()  # pyright: ignore[reportPrivateUsage]
        await close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.list_devices:
        list_devices()
        return 0
    with contextlib.suppress(KeyboardInterrupt):
        return asyncio.run(amain(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Run the Phase 1 voice loop on this PC: `uv run python -m voice`.

    uv run python -m voice [--input NAME|INDEX] [--output NAME|INDEX] [--barge-in any|wake]
    uv run python -m voice --list-devices

Starts (or reuses) the fast model's llama-server, loads STT, VAD, wake word and TTS, warms the
cached prefix, then listens for "hey jarvis". Spans go to <data_dir>/logs/voice-YYYYMMDD.jsonl,
tool calls to <data_dir>/audit/actions.jsonl, and, unless JARVIS_LOG_TRANSCRIPTS=false, one
record per turn to <data_dir>/conversations/conversation-YYYYMMDD.jsonl. Ctrl+C stops it; the
launcher (python -m launcher) runs it with --exit-on-stdin-eof.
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
from core.schedule import Scheduler
from core.services.llama_server import FastModelServer
from core.telemetry import JsonlSink, MemorySink, Telemetry, now_ms
from policy.dispatcher import Dispatcher
from tools.calculate import make_calculate
from tools.media import make_media
from tools.open_app import Opener, make_open_app
from tools.time_tool import make_get_time
from tools.timers import make_set_timer
from tools.weather import make_weather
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
    transcripts: bool = False,
) -> tuple[VoiceLoop, Callable[[], Any]]:
    """The whole stack. `mic` / `speaker` replace the local devices (benchmarks, tests).
    `transcripts`: log each turn to the conversation log (real use only, not benchmarks)."""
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
    opener = Opener()
    asyncio.get_running_loop().create_task(opener.warm())  # index the apps in the background
    scheduler = Scheduler(s.data_dir / "schedule.json")
    tools = [
        make_get_time(),
        make_calculate(),
        make_weather(s.home_location),
        make_open_app(opener),
        make_set_timer(scheduler),
        make_media(),
    ]  # D65 starter tools
    # owner, 2026-12-03: transcripts kept locally, the start of Phase 2's conversation log
    talk_sink = JsonlSink(s.data_dir / "conversations", "conversation") if transcripts else None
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
        transcript_sink=talk_sink.emit if talk_sink is not None else None,
    )  # fmt: skip
    print(f"prefix cached in {await warm(llm, persona, orch):.0f} ms", flush=True)
    loop = VoiceLoop(
        source, spk, vad, wake, stt, orch, tel,
        LoopConfig(followup_s=s.followup_s, barge_in=args.barge_in),
        on_state=on_state, on_text=on_text, pending=scheduler.pop_due, announce=orch.announce,
    )  # fmt: skip

    gateway = await start_gateway(s, args, stt, orch, tel)

    async def close() -> None:
        if gateway is not None:
            await gateway.stop()
        if local_mic is not None:
            local_mic.close()
        if local_spk is not None:
            local_spk.close()
        await llm.aclose()
        server.stop()
        log_sink.close()
        if talk_sink is not None:
            talk_sink.close()

    if local_mic is not None and local_spk is not None:
        local_mic.start()
        print(f"mic: {local_mic.device_name()}   speaker: {local_spk.device_name()}", flush=True)
    return loop, close


async def start_gateway(
    s: Settings, args: argparse.Namespace, stt: Any, orch: Orchestrator, tel: Telemetry
) -> Any:
    """The phone web client's gateway (D66), in this process so the phone shares the one
    Orchestrator. On only for the real loop (not benchmarks); a busy port never stops voice."""
    if not (getattr(args, "gateway", False) and s.gateway_enabled):
        return None
    from gateway.app import create_app
    from gateway.pairing import Pairing
    from gateway.server import CoreBrain, GatewayServer

    pairing = Pairing(s.data_dir / "gateway" / "devices.json",
                      announce=lambda line: print(line, flush=True))  # fmt: skip
    debug = s.data_dir / "debug" / "phone" if s.phone_debug_audio else None
    app = create_app(CoreBrain(stt, orch, s.phone_max_tier), pairing, tel, s.phone_max_tier, debug)
    gw = GatewayServer(app, "127.0.0.1", s.gateway_port)
    try:
        await gw.start()
    except BaseException as e:  # uvicorn exits via SystemExit on a bind error
        print(f"phone gateway off: {type(e).__name__}: {e}", flush=True)
        return None
    print(f"phone gateway: http://127.0.0.1:{s.gateway_port} (tailnet: python -m gateway "
          "setup-serve)", flush=True)  # fmt: skip
    return gw


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--input", help="mic: WASAPI device name substring or index")
    ap.add_argument("--output", help="speaker: WASAPI device name substring or index")
    ap.add_argument(
        "--barge-in", choices=("any", "wake", "off"), default="any",
        help="any: speech interrupts (headset, glasses); wake: only the wake word; off: nothing "
        "interrupts (speakers without echo cancellation)",
    )  # fmt: skip
    ap.add_argument("--no-gateway", action="store_true", help="no phone web client (D66)")
    ap.add_argument(
        "--exit-on-stdin-eof", action="store_true",
        help="stop cleanly when stdin closes (how the launcher stops it)",
    )  # fmt: skip
    return ap


async def amain(args: argparse.Namespace) -> int:
    s = get_settings()

    def state(st: State) -> None:
        print(f"[{st.value}]", flush=True)

    def text(who: str, t: str) -> None:
        print(f"{who:>6}: {t}", flush=True)

    args.gateway = not args.no_gateway
    loop, close = await build(s, args, on_state=state, on_text=text, transcripts=s.log_transcripts)
    print('Say "hey jarvis". Ctrl+C to stop.', flush=True)
    state(loop.state)  # the launcher's "ready" signal
    main_task = asyncio.current_task()
    if args.exit_on_stdin_eof and main_task is not None:
        watch_stdin(asyncio.get_running_loop(), main_task)
    try:
        await loop.run()
    except asyncio.CancelledError:
        print("[stopping] stdin closed", flush=True)
    finally:
        await loop._cancel_turn()  # pyright: ignore[reportPrivateUsage]
        await close()
    return 0


def watch_stdin(aloop: asyncio.AbstractEventLoop, task: asyncio.Task[Any]) -> None:
    """Cancel `task` when stdin reaches EOF: the launcher closes the pipe to stop the loop
    cleanly (Windows has no SIGTERM, and Ctrl+C can't be sent to one child)."""
    import threading

    def run() -> None:
        with contextlib.suppress(Exception):
            while sys.stdin.read(1024):
                pass
        aloop.call_soon_threadsafe(task.cancel)

    threading.Thread(target=run, name="stdin-eof", daemon=True).start()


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

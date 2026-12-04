"""Phone web client latency (D66): release-to-send → first audio, through the real stack.

    uv run python -m scripts.bench.phone_bench [--prompts 10] [--via-tailscale]

Builds the voice stack (fast model, STT, TTS, the one Orchestrator) without local devices,
starts the gateway on JARVIS_GATEWAY_PORT, and drives the real phone page in headless
Chromium. The mic is replaced by each prompt, synthesized with Piper and streamed in real
time while the button is held (tests/gateway/js/prompt_mic.js); playback is the page's real
Web Audio path. The page measures release → first audio start; the server adds its stages.

--via-tailscale opens the page at https://<this PC's tailnet name>/ instead of 127.0.0.1, so
the path includes `tailscale serve` (run `python -m gateway setup-serve` first). From this PC
that is the local tailnet stack, not mobile data.

Results: <data_dir>/bench/phone-<time>[-tailscale]/results.json and a printed summary.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import numpy as np

from core.config import get_settings
from core.telemetry import MemorySink, Telemetry

REPO = Path(__file__).resolve().parents[2]
PROMPT_MIC = REPO / "tests" / "gateway" / "js" / "prompt_mic.js"
PROMPTS = [
    "What time is it?", "What's the weather like?", "Tell me a short joke.",
    "How many minutes are in a day?", "Give me a quick tip for sleeping better.",
    "What day is it today?", "Name three planets.", "Explain what a CPU does in one sentence.",
    "Suggest something quick for dinner.", "Write a two line poem about rain.",
]  # fmt: skip


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


async def run(args: argparse.Namespace) -> dict[str, Any]:
    from playwright.async_api import async_playwright

    from gateway.__main__ import status
    from gateway.app import create_app
    from gateway.pairing import Pairing
    from gateway.server import CoreBrain, GatewayServer
    from scripts.bench_latency import synth_clips
    from voice.__main__ import build
    from voice.sim_audio import RecordingSink, ScriptedMic

    s = get_settings()
    out = (
        s.data_dir
        / "bench"
        / (f"phone-{datetime.now():%Y%m%d-%H%M%S}" + ("-tailscale" if args.via_tailscale else ""))
    )
    out.mkdir(parents=True, exist_ok=True)
    prompts = PROMPTS[: args.prompts]
    clips = synth_clips(s, prompts)
    url = f"http://127.0.0.1:{s.gateway_port}/"
    if args.via_tailscale:
        me = status().get("Self") or {}
        dns = str(me.get("DNSName", "")).rstrip(".") if isinstance(me, dict) else ""  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        if not dns:
            raise SystemExit("Tailscale isn't up on this PC: sign in, then setup-serve.")
        url = f"https://{dns}/"

    mem = MemorySink()
    ns = argparse.Namespace(input=None, output=None, barge_in="any")
    loop, close = await build(s, ns, extra_sink=mem, mic=ScriptedMic([]),
                              speaker=lambda r: RecordingSink(r))  # fmt: skip
    said: list[str] = []
    pairing = Pairing(out / "devices.json", said.append)
    tel = Telemetry(mem)
    app = create_app(CoreBrain(loop.stt, loop.turns, s.phone_max_tier), pairing, tel)
    gw = GatewayServer(app, "127.0.0.1", s.gateway_port)
    await gw.start()
    pairing.request_code()
    token = pairing.redeem(said[-1].split()[2], "bench")
    rows: list[dict[str, Any]] = []
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            ctx = await browser.new_context()
            await ctx.add_init_script(path=str(PROMPT_MIC))
            await ctx.add_init_script(f"localStorage.setItem('jarvis.token', {json.dumps(token)});")
            page = await ctx.new_page()
            await page.goto(url)
            await page.wait_for_function("document.body.dataset.state === 'idle'", timeout=30000)
            box = await page.locator("#talk").bounding_box()
            assert box is not None
            await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            for prompt, clip in zip(prompts, clips, strict=True):
                b64 = base64.b64encode(clip.astype(np.int16).tobytes()).decode()
                await page.evaluate(
                    "b => { const s = atob(b); const u = new Uint8Array(s.length);"
                    " for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);"
                    " window.__promptPcm = new Int16Array(u.buffer);"
                    " window.__lastReleaseToAudio = undefined; }",
                    b64,
                )  # fmt: skip
                n = await page.locator(".msg.jarvis").count()
                await page.mouse.down()
                await page.wait_for_timeout(int(len(clip) / 16) + 150)
                await page.mouse.up()
                await page.wait_for_function(
                    f"document.querySelectorAll('.msg.jarvis').length > {n}", timeout=60000
                )
                ms = await page.evaluate("window.__lastReleaseToAudio")
                heard = await page.locator(".msg.you").last.inner_text()
                reply = await page.locator(".msg.jarvis").last.inner_text()
                rows.append({"prompt": prompt, "heard": heard, "reply": reply,
                             "release_to_audio_ms": ms})  # fmt: skip
                print(f"{ms!s:>6} ms  {prompt!r} -> {reply[:70]!r}", flush=True)
                await page.wait_for_function("document.body.dataset.state === 'idle'",
                                             timeout=60000)  # fmt: skip
                await asyncio.sleep(1.0)
            await browser.close()
    finally:
        await gw.stop()
        await close()
    spans = [r for r in mem.records if r.get("kind") == "span"]

    def stage(name: str) -> list[float]:
        return [float(cast(float, r["dur_ms"])) for r in spans if r.get("name") == name]

    vals = [float(r["release_to_audio_ms"]) for r in rows if r["release_to_audio_ms"] is not None]
    summary = {
        "url": url, "n": len(rows), "measured": len(vals),
        "release_to_audio_ms": {"median": statistics.median(vals), "p90": pct(vals, 0.9),
                                "max": max(vals)} if vals else None,
        "server_stt_ms_median": statistics.median(stage("phone_stt"))
        if stage("phone_stt") else None,
        "server_release_to_first_audio_sent_ms_median": statistics.median(
            stage("phone_first_audio_sent")) if stage("phone_first_audio_sent") else None,
        "llm_first_token_ms_median": statistics.median(stage("llm_first_token"))
        if stage("llm_first_token") else None,
    }  # fmt: skip
    (out / "results.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1),
                                      encoding="utf-8")  # fmt: skip
    print(json.dumps(summary, indent=1))
    print(out)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--prompts", type=int, default=10)
    ap.add_argument("--via-tailscale", action="store_true")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()

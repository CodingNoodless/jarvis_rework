"""The phone page in real browser engines (D66), against a live gateway with a fake brain.

- WebKit (Safari's engine): pairing, hold to talk, tap to interrupt, reconnect after a dropped
  connection. Playwright's WebKit build for Windows has no Web Audio and no getUserMedia, so
  audio I/O is a fake (tests/gateway/js/fake_audio.js); everything else is the real page.
- Chromium: the real Web Audio capture path (a fake mic device fed from a WAV file) and the
  real playback path.

Skipped when the Playwright browsers aren't installed (CI): `uv run playwright install webkit
chromium`.
"""

from __future__ import annotations

import asyncio
import json
import socket
import struct
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.browser
pw = pytest.importorskip("playwright.sync_api")

from core.interfaces.types import AudioFrame  # noqa: E402
from core.telemetry import MemorySink, Telemetry  # noqa: E402
from gateway.app import create_app  # noqa: E402
from gateway.pairing import Pairing  # noqa: E402
from gateway.session import PhoneSink  # noqa: E402

JS = Path(__file__).resolve().parent / "js"


@dataclass
class Res:
    request_id: str = "r1"
    reply: str = "Here are the steps, sir."
    display: list[str] = field(
        default_factory=lambda: ["Here are the steps, sir.\n\n```bash\nsudo apt update\n```"]
    )
    cancelled: bool = False


class Brain:
    def __init__(self) -> None:
        self.heard: list[bytes] = []
        self.cancelled = 0
        self.speak_s = 0.3

    async def transcribe(self, pcm16k: bytes) -> str:
        self.heard.append(pcm16k)
        return "How do I update Ubuntu?"

    async def turn(self, text: str, sink: PhoneSink) -> Res:
        sink.begin()
        try:
            for _ in range(max(1, round(self.speak_s / 0.1))):
                await sink.play(AudioFrame(b"\x10\x00" * 2205, 22050))  # 100 ms each
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return Res()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Live:
    """The gateway app on a real uvicorn server in a thread."""

    def __init__(self, app: Any, port: int) -> None:
        self.app, self.port = app, port
        self.server: Any = None
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        import uvicorn

        cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning",
                             lifespan="off")  # fmt: skip
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return
            time.sleep(0.02)
        raise RuntimeError("gateway didn't start")

    def stop(self) -> None:
        self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(5)


@pytest.fixture
def gw(tmp_path: Path):  # type: ignore[no-untyped-def]
    said: list[str] = []
    brain = Brain()
    pairing = Pairing(tmp_path / "devices.json", said.append)
    app = create_app(brain, pairing, Telemetry(MemorySink()))
    live = Live(app, free_port())
    live.start()
    yield live, brain, pairing, said
    live.stop()


def launch(p: Any, engine: str, **kw: Any) -> Any:
    try:
        return getattr(p, engine).launch(**kw)
    except Exception as e:  # browsers not installed (CI)
        pytest.skip(f"{engine} not installed: {e}")


def paired_page(browser: Any, live: Live, pairing: Pairing, said: list[str], script: Path) -> Any:
    pairing.request_code()
    token = pairing.redeem(said[-1].split()[2], "test")
    ctx = browser.new_context()
    ctx.add_init_script(path=str(script))
    ctx.add_init_script(f"localStorage.setItem('jarvis.token', {json.dumps(token)});")
    page = ctx.new_page()
    page.goto(f"http://127.0.0.1:{live.port}/")
    page.wait_for_function("document.body.dataset.state === 'idle'", timeout=10000)
    return page


def hold(page: Any, ms: int) -> None:
    box = page.locator("#talk").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(ms)
    page.mouse.up()


def test_webkit_pairing_through_the_page(gw: Any) -> None:
    live, _, _, said = gw
    with pw.sync_playwright() as p:
        b = launch(p, "webkit")
        ctx = b.new_context()
        ctx.add_init_script(path=str(JS / "fake_audio.js"))
        page = ctx.new_page()
        page.goto(f"http://127.0.0.1:{live.port}/")
        page.locator("#pair").wait_for(state="visible")
        page.click("#pairRequest")
        page.wait_for_function("document.getElementById('pairMsg').textContent.includes('PC')")
        page.fill("#pairCode", "000000" if said[-1].split()[2] != "000000" else "111111")
        page.click("#pairSend")
        page.wait_for_function("document.getElementById('pairMsg').textContent.includes('match')")
        page.fill("#pairCode", said[-1].split()[2])
        page.click("#pairSend")
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=10000)
        assert page.evaluate("!!localStorage.getItem('jarvis.token')")
        b.close()


def test_webkit_talk_shows_text_and_code_and_measures_latency(gw: Any) -> None:
    live, brain, pairing, said = gw
    with pw.sync_playwright() as p:
        b = launch(p, "webkit")
        page = paired_page(b, live, pairing, said, JS / "fake_audio.js")
        hold(page, 600)
        page.wait_for_function("window.__lastReleaseToAudio !== undefined", timeout=10000)
        page.wait_for_selector(".msg.jarvis pre code")
        assert "sudo apt update" in page.inner_text(".msg.jarvis pre")
        assert page.inner_text(".msg.you") == "How do I update Ubuntu?"
        assert "Fake Mic (Ray-Ban Meta)" in page.inner_text("#route")
        assert len(brain.heard[0]) > 16000  # ~0.5 s of audio arrived
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=10000)
        b.close()


def test_webkit_tap_interrupts_jarvis(gw: Any) -> None:
    live, brain, pairing, said = gw
    brain.speak_s = 5.0
    with pw.sync_playwright() as p:
        b = launch(p, "webkit")
        page = paired_page(b, live, pairing, said, JS / "fake_audio.js")
        hold(page, 500)
        page.wait_for_function("document.body.dataset.state === 'speaking'", timeout=10000)
        hold(page, 80)  # a tap
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=5000)
        assert page.evaluate("window.__fakeAudio.stopped") >= 1
        for _ in range(50):
            if brain.cancelled:
                break
            time.sleep(0.05)
        assert brain.cancelled == 1
        b.close()


def test_webkit_reconnects_after_the_connection_drops(gw: Any) -> None:
    live, brain, pairing, said = gw
    with pw.sync_playwright() as p:
        b = launch(p, "webkit")
        page = paired_page(b, live, pairing, said, JS / "fake_audio.js")
        live.stop()  # the Core goes away (restart, relay hiccup)
        page.wait_for_function("document.body.dataset.state === 'offline'", timeout=10000)
        live.start()
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=20000)
        page.evaluate("window.__jarvis.ws.close()")  # the phone's side drops
        page.wait_for_function("document.body.dataset.state === 'offline'", timeout=10000)
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=20000)
        hold(page, 500)
        page.wait_for_selector(".msg.jarvis", timeout=10000)
        assert brain.heard
        b.close()


def tone_wav(path: Path, seconds: float = 3.0, rate: int = 48000) -> None:
    import math

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(seconds * rate))
        )
        w.writeframes(frames)


def test_chromium_real_capture_and_playback(gw: Any, tmp_path: Path) -> None:
    import numpy as np

    live, brain, pairing, said = gw
    wav = tmp_path / "tone.wav"
    tone_wav(wav)
    with pw.sync_playwright() as p:
        b = launch(p, "chromium", args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={wav}",
            "--autoplay-policy=no-user-gesture-required",
        ])  # fmt: skip
        ctx = b.new_context(permissions=["microphone"])
        pairing.request_code()
        token = pairing.redeem(said[-1].split()[2], "test")
        ctx.add_init_script(f"localStorage.setItem('jarvis.token', {json.dumps(token)});")
        page = ctx.new_page()
        page.goto(f"http://127.0.0.1:{live.port}/")
        page.wait_for_function("document.body.dataset.state === 'idle'", timeout=10000)
        hold(page, 1200)
        page.wait_for_function("window.__lastReleaseToAudio !== undefined", timeout=10000)
        page.wait_for_selector(".msg.jarvis")
        b.close()
    pcm = np.frombuffer(brain.heard[0], np.int16).astype(np.float32)
    assert 0.6 * 16000 < pcm.size < 1.6 * 16000  # 16 kHz, about the hold time
    assert np.sqrt((pcm**2).mean()) > 500  # the tone came through the real capture path

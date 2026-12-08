"""The phone WebSocket protocol (D66), end to end through the FastAPI app with a fake brain."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from core.interfaces.types import AudioFrame
from core.telemetry import MemorySink, Telemetry
from gateway.app import create_app
from gateway.pairing import Pairing
from gateway.session import PhoneSink

SPEECH = b"\x01\x00" * 16000  # 1 s of 16 kHz PCM


@dataclass
class Res:
    request_id: str = "r1"
    reply: str = "It is nine, sir."
    display: list[str] = field(default_factory=lambda: ["It is nine, sir."])
    cancelled: bool = False


class Brain:
    def __init__(self, delay: float = 0.0) -> None:
        self.heard: list[bytes] = []
        self.turns: list[str] = []
        self.delay = delay
        self.cancelled = 0

    async def transcribe(self, pcm16k: bytes) -> str:
        self.heard.append(pcm16k)
        return "What time is it?"

    async def turn(self, text: str, sink: PhoneSink) -> Res:
        self.turns.append(text)
        sink.begin()
        try:
            await sink.play(AudioFrame(b"\x02\x00" * 2205, 22050))
            await asyncio.sleep(self.delay)
            await sink.play(AudioFrame(b"\x03\x00" * 2205, 22050))
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return Res()


def setup(
    tmp: Path, brain: Brain, debug_dir: Path | None = None
) -> tuple[TestClient, str, MemorySink]:
    said: list[str] = []
    pairing = Pairing(tmp / "devices.json", said.append)
    spans = MemorySink()
    client = TestClient(create_app(brain, pairing, Telemetry(spans), debug_dir=debug_dir))
    assert client.post("/api/pair/request").json()["ok"]
    code = said[-1].split()[2]
    token = client.post("/api/pair", json={"code": code, "name": "iPhone"}).json()["token"]
    return client, token, spans


def recv_until(ws: Any, kind: str) -> tuple[list[dict[str, Any]], list[bytes]]:
    msgs: list[dict[str, Any]] = []
    audio: list[bytes] = []
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            audio.append(m["bytes"])
            continue
        d = json.loads(m["text"])
        msgs.append(d)
        if d["type"] == kind:
            return msgs, audio


def test_static_pages_manifest_and_icon(tmp_path: Path) -> None:
    client, _, _ = setup(tmp_path, Brain())
    assert "Hold to talk" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/../app.py").status_code == 404
    assert client.get("/manifest.webmanifest").json()["display"] == "standalone"
    png = client.get("/icon-180.png")
    assert png.headers["content-type"] == "image/png"
    assert png.content[:4] == b"\x89PNG"


def test_wrong_code_and_unpaired_socket(tmp_path: Path) -> None:
    client, _, _ = setup(tmp_path, Brain())
    assert client.post("/api/pair", json={"code": "999999"}).status_code == 403
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": "stolen"}))
        assert json.loads(ws.receive_text())["code"] == "unpaired"


def test_talk_turn_reply_and_metrics(tmp_path: Path) -> None:
    brain = Brain()
    client, token, spans = setup(tmp_path, brain)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": token, "mic": "Ray-Ban Meta"}))
        msgs, _ = recv_until(ws, "ready")
        assert msgs[-1]["max_tier"] == 1
        ws.send_text(json.dumps({"type": "start"}))
        for i in range(0, len(SPEECH), 1280):
            ws.send_bytes(SPEECH[i : i + 1280])
        ws.send_text(json.dumps({"type": "end"}))
        msgs, audio = recv_until(ws, "reply")
        kinds = [m["type"] for m in msgs]
        assert kinds.index("transcript") < kinds.index("audio_start") < kinds.index("reply")
        assert {"type": "state", "state": "speaking"} in msgs
        assert msgs[-1]["display"] == "It is nine, sir."
        assert len(audio) == 2
        assert brain.heard == [SPEECH]
        ws.send_text(json.dumps({"type": "metrics", "release_to_audio_ms": 640}))
        ws.send_text(json.dumps({"type": "ping"}))
        recv_until(ws, "pong")
    names = [r.get("name") for r in spans.records]
    assert "phone_release_to_audio" in names
    assert "phone_first_audio_sent" in names


def test_a_tap_is_not_a_turn(tmp_path: Path) -> None:
    brain = Brain()
    client, token, _ = setup(tmp_path, brain)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": token}))
        recv_until(ws, "ready")
        ws.send_text(json.dumps({"type": "start"}))
        ws.send_bytes(b"\x00\x00" * 800)  # 50 ms
        ws.send_text(json.dumps({"type": "end"}))
        ws.send_text(json.dumps({"type": "ping"}))
        recv_until(ws, "pong")
    assert brain.turns == []


@pytest.mark.parametrize("how", ["interrupt", "start"])
def test_interrupt_or_talking_over_cancels_the_turn(tmp_path: Path, how: str) -> None:
    brain = Brain(delay=5.0)
    client, token, _ = setup(tmp_path, brain)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": token}))
        recv_until(ws, "ready")
        ws.send_text(json.dumps({"type": "start"}))
        ws.send_bytes(SPEECH)
        ws.send_text(json.dumps({"type": "end"}))
        recv_until(ws, "audio_start")
        ws.send_text(json.dumps({"type": how}))
        msgs, _ = recv_until(ws, "state")
        while msgs[-1]["state"] not in ("idle", "listening"):
            msgs, _ = recv_until(ws, "state")
    assert brain.cancelled == 1


def test_holding_the_button_primes_the_gpu(tmp_path: Path) -> None:
    brain = Brain()
    primes: list[int] = []
    brain.prime = lambda: primes.append(1)  # type: ignore[attr-defined]
    client, token, _ = setup(tmp_path, brain)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": token}))
        recv_until(ws, "ready")
        ws.send_text(json.dumps({"type": "start"}))
        for i in range(0, len(SPEECH), 1280):
            ws.send_bytes(SPEECH[i : i + 1280])
        ws.send_text(json.dumps({"type": "end"}))
        recv_until(ws, "reply")
    assert len(primes) >= 2  # first chunk, then every 0.5 s


def _talk(client: TestClient, token: str, info: dict[str, Any] | None = None) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "token": token}))
        recv_until(ws, "ready")
        if info is not None:
            ws.send_text(json.dumps({"type": "audio_info", **info}))
        ws.send_text(json.dumps({"type": "start"}))
        ws.send_bytes(SPEECH)
        ws.send_text(json.dumps({"type": "end"}))
        recv_until(ws, "reply")


def test_audio_info_is_logged(tmp_path: Path) -> None:
    """O59: the rates and processing iOS applied reach the log."""
    client, token, spans = setup(tmp_path, Brain())
    info = {"ctx_rate": 48000, "track_rate": 24000, "echo_cancellation": True, "ua": "x" * 500}
    _talk(client, token, info)
    (ev,) = [r for r in spans.records if r.get("name") == "phone_audio_info"]
    assert ev["ctx_rate"] == 48000
    assert ev["track_rate"] == 24000
    assert ev["echo_cancellation"] is True
    assert len(str(ev["ua"])) == 120


def test_utterances_saved_only_when_debug_is_on(tmp_path: Path) -> None:
    client, token, _ = setup(tmp_path, Brain())
    _talk(client, token)
    assert not list(tmp_path.rglob("*.wav"))
    debug = tmp_path / "debug" / "phone"
    client, token, _ = setup(tmp_path / "on", Brain(), debug_dir=debug)
    _talk(client, token)
    (wav,) = debug.glob("*.wav")
    import wave

    with wave.open(str(wav)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 16000)
    assert wav.with_suffix(".txt").read_text(encoding="utf-8") == "What time is it?"

"""Gateway v0 (D66): the phone web client and its WebSocket, served inside the voice process.

Bound to 127.0.0.1 only. `tailscale serve` (never Funnel) gives it an HTTPS name inside the
tailnet: `python -m gateway setup-serve`. Every socket must present a paired device token.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
from functools import cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

from core.telemetry import Telemetry
from gateway.pairing import Pairing
from gateway.session import Brain, PhoneSession

STATIC = Path(__file__).resolve().parent / "static"
HELLO_TIMEOUT_S = 10.0
NO_CACHE = {"Cache-Control": "no-cache"}

MANIFEST = {
    "name": "JARVIS",
    "short_name": "JARVIS",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#05080c",
    "theme_color": "#05080c",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}


@cache
def icon_png(size: int) -> bytes:
    """The arc-reactor icon, drawn on demand (no binary files in the repo)."""
    from PIL import Image, ImageDraw, ImageFilter

    s = size
    img = Image.new("RGB", (s, s), (5, 8, 12))
    glow = Image.new("RGB", (s, s), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.ellipse((s * 0.18, s * 0.18, s * 0.82, s * 0.82), fill=(40, 170, 255))
    glow = glow.filter(ImageFilter.GaussianBlur(s * 0.08))
    img = Image.blend(img, glow, 0.55)
    d = ImageDraw.Draw(img)
    d.ellipse(
        (s * 0.22, s * 0.22, s * 0.78, s * 0.78), outline=(150, 220, 255), width=max(2, s // 40)
    )
    d.ellipse((s * 0.36, s * 0.36, s * 0.64, s * 0.64), fill=(220, 245, 255))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def create_app(
    brain: Brain,
    pairing: Pairing,
    telemetry: Telemetry,
    max_tier: int = 1,
    debug_dir: Path | None = None,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers=NO_CACHE)

    @app.get("/static/{name}")
    async def static(name: str) -> Response:
        path = (STATIC / name).resolve()
        if path.parent != STATIC or not path.is_file():
            return Response(status_code=404)
        return FileResponse(path, headers=NO_CACHE)

    @app.get("/manifest.webmanifest")
    async def manifest() -> Response:
        return Response(json.dumps(MANIFEST), media_type="application/manifest+json")

    @app.get("/icon-{size}.png")
    async def icon(size: int) -> Response:
        if size not in (180, 192, 512):
            return Response(status_code=404)
        return Response(icon_png(size), media_type="image/png")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.post("/api/pair/request")
    async def pair_request() -> dict[str, Any]:
        pairing.request_code()
        return {"ok": True, "message": "A 6-digit code is showing on your PC."}

    @app.post("/api/pair")
    async def pair(body: dict[str, Any]) -> JSONResponse:
        token = pairing.redeem(str(body.get("code", "")), str(body.get("name", "phone")))
        if token is None:
            return JSONResponse({"ok": False, "message": "That code didn't match."}, 403)
        telemetry.event("phone_paired")
        return JSONResponse({"ok": True, "token": token})

    @app.websocket("/ws")
    async def ws(sock: WebSocket) -> None:
        await sock.accept()
        lock = asyncio.Lock()

        async def send(msg: dict[str, Any] | bytes) -> None:
            async with lock:
                if isinstance(msg, bytes):
                    await sock.send_bytes(msg)
                else:
                    await sock.send_text(json.dumps(msg))

        try:
            hello = json.loads(await asyncio.wait_for(sock.receive_text(), HELLO_TIMEOUT_S))
        except (TimeoutError, ValueError, WebSocketDisconnect):
            with contextlib.suppress(Exception):
                await sock.close(4400)
            return
        device = (
            pairing.verify(str(hello.get("token", ""))) if hello.get("type") == "hello" else None
        )
        if device is None:
            await send({"type": "error", "code": "unpaired", "message": "Pair this phone first."})
            await sock.close(4401)
            return
        telemetry.event("phone_connected", mic=str(hello.get("mic", ""))[:80])
        session = PhoneSession(send, brain, telemetry, debug_dir)
        await send({"type": "ready", "device": device.name, "max_tier": max_tier})
        await session.state("idle")
        try:
            while True:
                m = await sock.receive()
                if m.get("type") == "websocket.disconnect":
                    break
                if m.get("bytes") is not None:
                    session.on_audio(m["bytes"])
                elif m.get("text") is not None:
                    with contextlib.suppress(ValueError):
                        await session.on_message(json.loads(m["text"]))
        except WebSocketDisconnect:
            pass
        finally:
            await session.close()
            telemetry.event("phone_disconnected")

    return app

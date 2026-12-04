"""Phone pairing (D66): a 6-digit code shown on the PC, swapped once for a device token.

The page asks for a code; the gateway makes one (valid 10 minutes, 5 tries) and announces it
on the PC (stdout → the launcher's notification and log). The phone sends the code back and
gets a random token, which it keeps in localStorage and presents on every connection. Only the
token's SHA-256 is stored, in <data_dir>/gateway/devices.json. The gateway is reachable only
inside the tailnet (tailscale serve, never Funnel); this token is the second lock.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

CODE_TTL_S = 600.0
CODE_TRIES = 5


@dataclass
class Device:
    name: str
    token_sha256: str
    created: float
    last_seen: float


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Pairing:
    def __init__(
        self,
        store: Path,
        announce: Callable[[str], None] = print,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.announce = announce
        self.clock = clock
        self._lock = threading.Lock()
        self._code: tuple[str, float] | None = None  # (code, expires)
        self._tries = 0
        self._devices: list[Device] = self._load()

    def _load(self) -> list[Device]:
        try:
            return [Device(**d) for d in json.loads(self.store.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(d) for d in self._devices], indent=1), encoding="utf-8")
        tmp.replace(self.store)

    def request_code(self) -> float:
        """Make a fresh code and announce it on the PC; returns its expiry time."""
        with self._lock:
            code = f"{secrets.randbelow(1_000_000):06d}"
            expires = self.clock() + CODE_TTL_S
            self._code, self._tries = (code, expires), 0
        self.announce(f"PAIRING CODE {code} (for the JARVIS phone page; expires in 10 minutes)")
        return expires

    def redeem(self, code: str, name: str = "phone") -> str | None:
        """The device token for a correct, unexpired code (once), else None."""
        with self._lock:
            if self._code is None or self.clock() > self._code[1]:
                self._code = None
                return None
            self._tries += 1
            if not secrets.compare_digest(code.strip(), self._code[0]):
                if self._tries >= CODE_TRIES:
                    self._code = None
                return None
            self._code = None
            token = secrets.token_urlsafe(32)
            now = self.clock()
            self._devices.append(Device(name[:40] or "phone", _sha(token), now, now))
            self._save()
            return token

    def verify(self, token: str) -> Device | None:
        if not token:
            return None
        h = _sha(token)
        with self._lock:
            for d in self._devices:
                if secrets.compare_digest(d.token_sha256, h):
                    d.last_seen = self.clock()
                    return d
        return None

    def devices(self) -> list[Device]:
        with self._lock:
            return list(self._devices)

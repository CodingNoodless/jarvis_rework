"""Keeps the fast model's llama-server and the voice loop running (O49 → D61).

- The llama-server is owned here, so a voice-loop restart reuses the loaded model (seconds, not
  a full load). It is health-checked every 30 s and after a resume, and restarted if it fails.
- The voice loop runs as a child process (`python -m voice --exit-on-stdin-eof`) on the first
  connected audio profile. Its output goes to the launcher log; its "[state]" lines drive the
  tray icon.
- Restarts: the child exits (backoff 5 s, 15 s, 60 s, then every 120 s; reset after 5 minutes
  of running), the PC resumes from sleep (a wall-clock jump; Bluetooth audio streams don't
  survive sleep), the profile's devices disappear, or a higher-priority profile appears while
  the loop is idle (the glasses come back).
- A profile whose loop dies twice in a row before it ever leaves "starting" is benched: the
  next connected profile runs instead. A listed device can still fail to open (another app
  holds it in exclusive mode), and retrying it forever leaves JARVIS deaf. The bench clears when
  the device list changes or on a tray Restart; with no other profile connected it is retried.
- Stop: close the child's stdin (a clean exit), terminate after 15 s.

`tick()` is one pass of the loop, so the policy is testable without processes or devices.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Protocol

from launcher.log import LauncherLog
from launcher.profiles import Device, Profile, connected, pick

REPO = Path(__file__).resolve().parent.parent
BACKOFF_S = (5.0, 15.0, 60.0, 120.0)
STABLE_S = 300.0  # a child that ran this long resets the backoff
RESUME_GAP_S = 30.0  # a wall-clock jump this large between ticks means the PC slept
SCAN_EVERY_S = 10.0
HEALTH_EVERY_S = 30.0
STOP_WAIT_S = 15.0
BENCH_AFTER = 2  # consecutive failed starts on one profile before falling back


class Child(Protocol):
    def poll(self) -> int | None: ...
    def stop(self) -> None: ...


class Server(Protocol):
    def start(self) -> None: ...
    def healthy(self) -> bool: ...
    def stop(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Status:
    state: str = "starting"  # starting | idle | listening | thinking | speaking | follow_up |
    # restarting | waiting for devices | paused | stopped
    profile: str | None = None
    detail: str = ""
    restarts: int = 0
    since: float = 0.0


class VoiceChild:
    """The voice loop process; stdout lines go to `on_line`."""

    def __init__(self, profile: Profile, on_line: Callable[[str], None]) -> None:
        exe = Path(sys.executable)
        py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
        args = [str(py), "-m", "voice", "--input", profile.input, "--barge-in", profile.barge_in,
                "--exit-on-stdin-eof"]  # fmt: skip
        if profile.output:
            args += ["--output", profile.output]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            args, cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=flags,
            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
        )  # fmt: skip
        self._reader = threading.Thread(
            target=self._read, args=(self.proc.stdout, on_line), daemon=True
        )
        self._reader.start()

    @staticmethod
    def _read(stream: IO[bytes] | None, on_line: Callable[[str], None]) -> None:
        if stream is None:
            return
        for raw in iter(stream.readline, b""):
            on_line(raw.decode("utf-8", "replace").rstrip())

    def poll(self) -> int | None:
        return self.proc.poll()

    def stop(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()  # the loop exits cleanly on EOF
            self.proc.wait(timeout=STOP_WAIT_S)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.terminate()
            self.proc.wait(timeout=10)


class LlamaServer:
    """The fast model's llama-server, through core.services (sync wrappers for this thread)."""

    def __init__(self) -> None:
        from core.config import get_settings
        from core.services.llama_server import FastModelServer

        self.settings = get_settings()
        self.server = FastModelServer(self.settings)

    def start(self) -> None:
        import asyncio

        from voice.stt_whisper import add_cuda_dlls

        add_cuda_dlls(self.settings.data_dir / "bin" / "llama.cpp" / self.settings.llama_cpp_tag)
        asyncio.run(self.server.start())

    def healthy(self) -> bool:
        import httpx

        try:
            return httpx.get(f"{self.server.root}/health", timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    def stop(self) -> None:
        self.server.stop()


class Supervisor:
    def __init__(
        self,
        profiles: tuple[Profile, ...],
        log: LauncherLog,
        *,
        scan: Callable[[], list[Device]],
        spawn: Callable[[Profile, Callable[[str], None]], Child],
        server: Server,
        clock: Callable[[], float] = time.time,
        on_status: Callable[[Status], None] | None = None,
        on_notice: Callable[[str], None] | None = None,
    ) -> None:
        self.profiles = profiles
        self.log = log
        self.scan = scan
        self.spawn = spawn
        self.server = server
        self.clock = clock
        self.on_status = on_status
        self.on_notice = on_notice  # e.g. the phone pairing code, as a Windows notification
        self.status = Status(since=clock())
        self.child: Child | None = None
        self.profile: Profile | None = None
        self.paused = False
        self.quitting = False
        self.failures = 0
        self.start_failures: dict[str, int] = {}  # profile -> consecutive exits while starting
        self.benched: set[str] = set()
        self.next_start = 0.0
        self.started_at = 0.0
        self.child_state = "starting"
        self.devices: list[Device] = []
        self._last_tick = clock()
        self._last_scan = -1e18
        self._last_health = clock()
        self._server_up = False
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # --- control (tray thread) ------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="supervisor", daemon=True)
        self._thread.start()

    def request_restart(self, reason: str) -> None:
        with self._lock:
            self._clear_bench()
            self._restart(reason)
        self._wake.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self.paused = paused
            self.log.event("PAUSE" if paused else "UNPAUSE", "listening paused from the tray"
                           if paused else "listening resumed from the tray")  # fmt: skip
            if paused:
                self._stop_child("paused")
            else:
                self.next_start = 0.0
        self._wake.set()

    def quit(self) -> None:
        with self._lock:
            self.quitting = True
            self._stop_child("quit")
            self.log.event("STOP", "llama-server stopping (quit)")
            self.server.stop()
            self._set("stopped")
        self._wake.set()

    # --- the loop -------------------------------------------------------------------------

    def _run(self) -> None:
        self.log.event("START", "launcher started")
        while not self.quitting:
            try:
                with self._lock:
                    self.tick()
            except Exception as e:  # the supervisor itself must not die
                self.log.event("ERROR", f"supervisor: {type(e).__name__}: {e}")
            self._wake.wait(2.0)
            self._wake.clear()

    def tick(self) -> None:
        """One pass: resume check, server, devices, child."""
        if self.quitting:
            return
        now = self.clock()
        gap = now - self._last_tick
        self._last_tick = now
        resumed = gap > RESUME_GAP_S
        if resumed:
            self.log.event("RESUME", f"woke from sleep ({gap:.0f} s gap)")
        self._ensure_server(now, force=resumed)
        if not self._server_up:
            return
        if resumed or now - self._last_scan >= SCAN_EVERY_S:
            self._rescan(now)
        if resumed and self.child is not None:
            self._restart("resume from sleep")
        if self.paused:
            self._set("paused")
            return
        if self.child is not None:
            self._watch_child(now)
        if self.child is None and now >= self.next_start:
            self._start_child(now)

    def _ensure_server(self, now: float, *, force: bool) -> None:
        if self._server_up and not force and now - self._last_health < HEALTH_EVERY_S:
            return
        self._last_health = now
        if self._server_up and self.server.healthy():
            return
        if self._server_up:
            self.log.event("SERVER", "llama-server not healthy: restarting it")
            self._stop_child("llama-server restart")
            self.server.stop()
        self._set("starting", "loading the fast model")
        try:
            self.server.start()
            self._server_up = True
            self.log.event("SERVER", "llama-server ready")
        except Exception as e:
            self._server_up = False
            self.log.event("ERROR", f"llama-server failed to start: {type(e).__name__}: {e}")
            self._set("restarting", "the fast model failed to start; retrying")

    def _rescan(self, now: float) -> None:
        self._last_scan = now
        devices = self.scan()
        names = sorted(d.name for d in devices)
        if names != sorted(d.name for d in self.devices):
            self._clear_bench()
            best = self._pick(devices)
            self.log.event("DEVICES", f"changed; best profile: {best.name if best else 'none'}")
        self.devices = devices

    def _watch_child(self, now: float) -> None:
        assert self.child is not None
        assert self.profile is not None
        code = self.child.poll()
        if code is not None:
            ran = now - self.started_at
            self.log.event("EXIT", f"voice loop exited with code {code} after {ran:.0f} s")
            self.child = None
            self.failures = 0 if ran >= STABLE_S else self.failures + 1
            self._count_start_failure(self.profile)
            delay = BACKOFF_S[min(max(self.failures - 1, 0), len(BACKOFF_S) - 1)]
            self.next_start = now + (0.0 if self.failures == 0 else delay)
            self._bump_restarts()
            self._set("restarting", f"exited ({code}); restarting in {self.next_start - now:.0f} s")
            return
        if not connected(self.profile, self.devices):
            self._restart(f"devices of {self.profile.name!r} disconnected")
            return
        best = self._pick(self.devices)
        if (best is not None and best != self.profile
                and self.profiles.index(best) < self.profiles.index(self.profile)
                and self.child_state == "idle"):  # fmt: skip
            self._restart(f"switching to {best.name!r}")

    def _pick(self, devices: list[Device]) -> Profile | None:
        """The best connected profile that isn't benched; a benched one if nothing else is."""
        usable = tuple(p for p in self.profiles if p.name not in self.benched)
        return pick(usable, devices) or pick(self.profiles, devices)

    def _count_start_failure(self, profile: Profile) -> None:
        if self.child_state != "starting":  # it came up, so the devices open
            self.start_failures.pop(profile.name, None)
            return
        n = self.start_failures.get(profile.name, 0) + 1
        self.start_failures[profile.name] = n
        if n >= BENCH_AFTER and profile.name not in self.benched:
            self.benched.add(profile.name)
            fallback = self._pick(self.devices)
            self.log.event(
                "DEVICES",
                f"{profile.name!r} failed to start {n} times in a row; benched until the "
                f"devices change or a Restart; falling back to "
                f"{fallback.name if fallback else 'none'!r}",
            )
            if fallback is not None and fallback != profile:
                self.failures = 0  # a different profile starts fresh, not after a backoff

    def _clear_bench(self) -> None:
        self.benched.clear()
        self.start_failures.clear()

    def _start_child(self, now: float) -> None:
        profile = self._pick(self.devices)
        if profile is None:
            if self.status.state != "waiting for devices":
                self.log.event("DEVICES", "no profile connected; waiting")
            self._set("waiting for devices", "connect the glasses or another profile's devices")
            return
        self.profile = profile
        self.child_state = "starting"
        self.started_at = now
        out = profile.output or "default"
        self.log.event(
            "START",
            f"voice loop on {profile.name!r} (in {profile.input!r}, out {out!r}, "
            f"barge-in {profile.barge_in})",
        )
        try:
            self.child = self.spawn(profile, self._on_line)
            self._set("starting", f"loading the voice stack on {profile.name}")
        except Exception as e:
            self.log.event("ERROR", f"voice loop failed to start: {type(e).__name__}: {e}")
            self.failures += 1
            self.next_start = now + BACKOFF_S[min(self.failures - 1, len(BACKOFF_S) - 1)]

    def _restart(self, reason: str) -> None:
        self.log.event("RESTART", reason)
        self._stop_child(reason)
        self._bump_restarts()
        self.next_start = 0.0
        self.failures = 0

    def _stop_child(self, reason: str) -> None:
        if self.child is not None:
            self.log.event("STOP", f"voice loop ({reason})")
            self.child.stop()
            self.child = None

    def _bump_restarts(self) -> None:
        self.status = replace(self.status, restarts=self.status.restarts + 1)

    def _on_line(self, line: str) -> None:
        if line.startswith("[") and line.endswith("]") and " " not in line:
            self.child_state = line[1:-1]
            self._set(self.child_state)
            return
        self.log.write(f"  voice | {line}")
        if line.startswith("PAIRING CODE") and self.on_notice is not None:
            self.on_notice(line)

    def _set(self, state: str, detail: str = "") -> None:
        prof = self.profile.name if self.profile is not None and self.child is not None else None
        if (state, detail, prof) != (self.status.state, self.status.detail, self.status.profile):
            self.status = replace(self.status, state=state, detail=detail, profile=prof,
                                  since=self.clock())  # fmt: skip
            if self.on_status is not None:
                self.on_status(self.status)

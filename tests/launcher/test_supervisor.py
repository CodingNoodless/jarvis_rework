"""The launcher's restart policy (D61), with fake processes, devices and clock."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from launcher.log import LauncherLog
from launcher.profiles import DEFAULT_PROFILES, Device, Profile, parse_profiles, pick
from launcher.supervisor import Supervisor

GLASSES = [Device("Headset (RB Meta 013Z)", True, False),
           Device("Headphones (RB Meta 013Z)", False, True)]  # fmt: skip
RODE = [Device("Microphone (6- RODE NT-USB)", True, False),
        Device("Speakers (6- RODE NT-USB)", False, True),
        Device("Realtek Digital Output (Realtek(R) Audio)", False, True)]  # fmt: skip
EARPODS = [Device("Headset (EarPods)", True, True)]


class FakeChild:
    def __init__(self) -> None:
        self.code: int | None = None
        self.stopped = False

    def poll(self) -> int | None:
        return self.code

    def stop(self) -> None:
        self.stopped = True


class FakeServer:
    def __init__(self) -> None:
        self.starts = 0
        self.ok = True

    def start(self) -> None:
        self.starts += 1

    def healthy(self) -> bool:
        return self.ok

    def stop(self) -> None:
        pass


class World:
    def __init__(self, tmp: Path, devices: list[Device]) -> None:
        self.t = 1000.0
        self.devices = devices
        self.children: list[tuple[Profile, FakeChild]] = []
        self.server = FakeServer()
        self.log_dir = tmp
        self.sup = Supervisor(
            DEFAULT_PROFILES, LauncherLog(tmp), scan=lambda: list(self.devices),
            spawn=self.spawn, server=self.server, clock=lambda: self.t,
        )  # fmt: skip

    def spawn(self, p: Profile, on_line: Callable[[str], None]) -> FakeChild:
        c = FakeChild()
        self.children.append((p, c))
        self.on_line = on_line
        return c

    def step(self, dt: float = 2.0) -> None:
        self.t += dt
        self.sup.tick()

    def log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in self.log_dir.glob("launcher-*.log"))


def test_profiles_in_priority_order() -> None:
    assert pick(DEFAULT_PROFILES, GLASSES + RODE + EARPODS).name == "glasses"  # type: ignore[union-attr]
    assert pick(DEFAULT_PROFILES, RODE + EARPODS).name == "rode + earpods"  # type: ignore[union-attr]
    speakers = pick(DEFAULT_PROFILES, RODE)
    assert speakers is not None
    assert (speakers.name, speakers.barge_in) == ("speakers", "off")
    assert pick(DEFAULT_PROFILES, []) is None


def test_profiles_parse_from_json() -> None:
    ps = parse_profiles('[{"name": "desk", "input": "RODE", "output": "", "barge_in": "off"}]')
    assert ps == (Profile("desk", "RODE", "", "off"),)


def test_starts_server_then_best_profile(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES + RODE)
    w.step()
    assert w.server.starts == 1
    assert [p.name for p, _ in w.children] == ["glasses"]


def test_crash_restarts_with_backoff(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES)
    w.step()
    w.children[-1][1].code = 1
    w.step()  # exit seen after 2 s: backoff 5 s
    assert len(w.children) == 1
    w.step(6)
    assert len(w.children) == 2
    assert "EXIT" in w.log()


def test_resume_from_sleep_restarts_the_loop_and_checks_the_server(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES)
    w.step()
    first = w.children[-1][1]
    w.step(3600)  # the PC slept an hour
    assert first.stopped
    assert len(w.children) == 2
    assert "woke from sleep" in w.log()


def test_lost_glasses_fall_back_then_switch_back_when_idle(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES + RODE + EARPODS)
    w.step()
    w.devices = RODE + EARPODS  # the glasses go flat
    w.step(11)
    assert [p.name for p, _ in w.children] == ["glasses", "rode + earpods"]
    w.devices = GLASSES + RODE + EARPODS
    w.on_line("[speaking]")
    w.step(11)
    assert len(w.children) == 2  # never mid-reply
    w.on_line("[idle]")
    w.step(2)
    assert [p.name for p, _ in w.children][-1] == "glasses"


def test_waits_when_nothing_is_connected(tmp_path: Path) -> None:
    w = World(tmp_path, [])
    w.step()
    assert w.children == []
    assert w.sup.status.state == "waiting for devices"


def test_pause_stops_the_loop_and_unpause_starts_it(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES)
    w.step()
    w.sup.set_paused(True)
    w.step()
    assert w.children[-1][1].stopped
    assert w.sup.status.state == "paused"
    w.sup.set_paused(False)
    w.step()
    assert len(w.children) == 2


def test_unhealthy_server_is_restarted(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES)
    w.step()
    w.server.ok = False
    w.step(31)
    assert w.server.starts == 2


def test_pairing_code_line_becomes_a_notice(tmp_path: Path) -> None:
    w = World(tmp_path, GLASSES)
    notices: list[str] = []
    w.sup.on_notice = notices.append
    w.step()
    w.on_line("PAIRING CODE 123456 (for the JARVIS phone page; expires in 10 minutes)")
    w.on_line("phone gateway: http://127.0.0.1:8765")
    assert notices == ["PAIRING CODE 123456 (for the JARVIS phone page; expires in 10 minutes)"]


def _fail_while_starting(w: World) -> None:
    w.children[-1][1].code = 1
    w.step()


def test_profile_that_cannot_open_is_benched_and_falls_back(tmp_path: Path) -> None:
    """2026-12-07: the EarPods output was listed but held exclusively by another app; the loop
    died opening it every 2 minutes for an hour instead of falling back to the speakers."""
    w = World(tmp_path, RODE + EARPODS)
    w.step()
    _fail_while_starting(w)
    w.step(6)  # first failure: same profile after the 5 s backoff
    assert [p.name for p, _ in w.children] == ["rode + earpods"] * 2
    _fail_while_starting(w)
    w.step()  # second failure: benched, the next profile starts with no backoff
    assert [p.name for p, _ in w.children][-1] == "speakers"
    assert "benched" in w.log()
    w.on_line("[idle]")
    w.step(11)
    assert [p.name for p, _ in w.children][-1] == "speakers"  # no switch back while benched


def test_bench_clears_when_devices_change(tmp_path: Path) -> None:
    w = World(tmp_path, RODE + EARPODS)
    w.step()
    for _ in range(2):
        _fail_while_starting(w)
        w.step(6)
    assert [p.name for p, _ in w.children][-1] == "speakers"
    w.devices = RODE  # unplugged ...
    w.step(11)
    w.devices = RODE + EARPODS  # ... and back: worth another try
    w.on_line("[idle]")
    w.step(11)
    w.step()
    assert [p.name for p, _ in w.children][-1] == "rode + earpods"


def test_restart_from_tray_clears_the_bench(tmp_path: Path) -> None:
    w = World(tmp_path, RODE + EARPODS)
    w.step()
    for _ in range(2):
        _fail_while_starting(w)
        w.step(6)
    w.sup.request_restart("tray")
    w.step()
    assert [p.name for p, _ in w.children][-1] == "rode + earpods"


def test_a_profile_that_started_once_is_not_benched(tmp_path: Path) -> None:
    w = World(tmp_path, RODE + EARPODS)
    w.step()
    for _ in range(3):
        w.on_line("[idle]")  # it came up, then crashed later: an ordinary crash, not a bad device
        w.children[-1][1].code = 1
        w.step()
        w.step(130)
    assert {p.name for p, _ in w.children} == {"rode + earpods"}


def test_only_profile_failing_is_still_retried(tmp_path: Path) -> None:
    w = World(tmp_path, RODE)
    w.step()
    for _ in range(3):
        _fail_while_starting(w)
        w.step(130)
    assert [p.name for p, _ in w.children] == ["speakers"] * 4

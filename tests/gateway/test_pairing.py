"""Phone pairing (D66): one-time codes, hashed tokens, limited tries."""

from __future__ import annotations

import json
from pathlib import Path

from gateway.pairing import CODE_TRIES, CODE_TTL_S, Pairing


class Clock:
    t = 1_000.0

    def __call__(self) -> float:
        return self.t


def make(tmp: Path) -> tuple[Pairing, list[str], Clock]:
    said: list[str] = []
    clock = Clock()
    return Pairing(tmp / "devices.json", said.append, clock), said, clock


def code_of(said: list[str]) -> str:
    return said[-1].split()[2]


def test_pair_once_and_verify(tmp_path: Path) -> None:
    p, said, _ = make(tmp_path)
    p.request_code()
    code = code_of(said)
    assert len(code) == 6
    token = p.redeem(code, "iPhone")
    assert token is not None
    assert p.redeem(code) is None  # single use
    assert p.verify(token) is not None
    assert p.verify("nope") is None
    stored = (tmp_path / "devices.json").read_text(encoding="utf-8")
    assert token not in stored  # only the hash is kept
    assert json.loads(stored)[0]["name"] == "iPhone"
    again, _, _ = make(tmp_path)  # survives a restart
    assert again.verify(token) is not None


def test_codes_expire_and_lock_after_tries(tmp_path: Path) -> None:
    p, said, clock = make(tmp_path)
    p.request_code()
    clock.t += CODE_TTL_S + 1
    assert p.redeem(code_of(said)) is None
    p.request_code()
    code = code_of(said)
    for _ in range(CODE_TRIES):
        assert p.redeem("000000" if code != "000000" else "111111") is None
    assert p.redeem(code) is None  # locked after too many wrong tries

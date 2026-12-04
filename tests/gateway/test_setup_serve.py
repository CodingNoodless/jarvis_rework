"""`python -m gateway setup-serve` (D66): tailnet only, never Funnel."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

import gateway.__main__ as g


def fake_ts(responses: dict[str, Any], calls: list[tuple[str, ...]]) -> Any:
    def ts(*args: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        key = " ".join(args)
        out = responses.get(key, {})
        return subprocess.CompletedProcess(args, 0, json.dumps(out) if out else "", "")

    return ts


RUNNING = {"BackendState": "Running", "Self": {"DNSName": "batcave.tail1234.ts.net."},
           "CertDomains": ["batcave.tail1234.ts.net"]}  # fmt: skip


def test_serves_inside_the_tailnet_and_prints_the_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(g, "ts", fake_ts({"status --json": RUNNING}, calls))
    assert g.setup_serve() == 0
    assert ("serve", "--bg", "--yes", "--https=443", "http://127.0.0.1:8765") in calls
    assert not any("funnel" in c for call in calls for c in call)
    assert "https://batcave.tail1234.ts.net/" in capsys.readouterr().out


def test_refuses_when_tailscale_is_down_or_funnel_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(g, "ts", fake_ts({"status --json": {"BackendState": "NeedsLogin"}}, calls))
    assert g.setup_serve() == 1
    funnel = {"AllowFunnel": {"batcave.tail1234.ts.net:443": True}}
    monkeypatch.setattr(g, "ts", fake_ts({"status --json": RUNNING, "serve status --json": funnel},
                                         calls := []))  # fmt: skip
    assert g.setup_serve() == 1
    assert not any(c[:2] == ("serve", "--bg") for c in calls)


def test_https_certificates_off(monkeypatch: pytest.MonkeyPatch) -> None:
    no_certs = {**RUNNING, "CertDomains": None}
    monkeypatch.setattr(g, "ts", fake_ts({"status --json": no_certs}, []))
    assert g.setup_serve() == 1

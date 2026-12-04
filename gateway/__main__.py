"""Gateway helpers.

    uv run python -m gateway setup-serve     # HTTPS inside the tailnet via `tailscale serve`
    uv run python -m gateway serve-off       # remove that serve config
    uv run python -m gateway devices         # paired phones

`setup-serve` never uses Funnel and refuses to run if Funnel is on for this node: the phone
page must not be reachable from the public internet (owner, 2026-12-04).
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, cast

from core.config import get_settings


def ts(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["tailscale", *args], capture_output=True, text=True, timeout=30)


def as_json(out: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    if out.returncode != 0 or not out.stdout.strip():
        return {}
    data: Any = json.loads(out.stdout)
    return cast(dict[str, Any], data) if isinstance(data, dict) else {}


def status() -> dict[str, Any]:
    return as_json(ts("status", "--json"))


def funnel_on(serve_json: dict[str, Any]) -> bool:
    funnel: Any = serve_json.get("AllowFunnel") or {}
    return isinstance(funnel, dict) and any(cast(dict[str, Any], funnel).values())


def setup_serve() -> int:
    s = get_settings()
    st = status()
    if st.get("BackendState") != "Running":
        print(
            "Tailscale isn't connected on this PC. Open the Tailscale app (or run "
            "`tailscale up`), sign in, then run this again."
        )
        return 1
    me: Any = st.get("Self") or {}
    dns = (
        str(cast(dict[str, Any], me).get("DNSName", "")).rstrip(".") if isinstance(me, dict) else ""
    )
    if not dns or not st.get("CertDomains"):
        print(
            "HTTPS certificates are off for this tailnet. In the Tailscale admin console: "
            "DNS -> enable MagicDNS and HTTPS Certificates. Then run this again."
        )
        return 1
    if funnel_on(as_json(ts("serve", "status", "--json"))):
        print("Funnel is ON for this node: refusing. Turn it off (`tailscale funnel reset`).")
        return 1
    target = f"http://127.0.0.1:{s.gateway_port}"
    r = ts("serve", "--bg", "--yes", "--https=443", target)
    if r.returncode != 0:
        print("tailscale serve failed:", (r.stderr or r.stdout).strip())
        return 1
    if funnel_on(as_json(ts("serve", "status", "--json"))):
        ts("serve", "reset")
        print("Funnel turned up after serve: reset it, refusing.")
        return 1
    print(f"Serving {target} inside the tailnet only (no Funnel).")
    print(f"Open on your iPhone:  https://{dns}/")
    return 0


def serve_off() -> int:
    r = ts("serve", "--https=443", "off")
    print((r.stdout or r.stderr).strip() or "off")
    return r.returncode


def devices() -> int:
    from gateway.pairing import Pairing

    for d in Pairing(get_settings().data_dir / "gateway" / "devices.json").devices():
        print(d.name, "paired", d.created, "last seen", d.last_seen)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else ""
    return {"setup-serve": setup_serve, "serve-off": serve_off, "devices": devices}.get(
        cmd, lambda: print(__doc__) or 2
    )()


if __name__ == "__main__":
    raise SystemExit(main())

"""Spend check before any rented-GPU session (D44). Reads the RunPod account's balance and
spend rate (read-only, API v2; it never starts, stops or rents anything) and stops if the
session's estimate would push total spend over the stop line.

- Cap: JARVIS_GPU_RENTAL_CAP_USD (the prepaid credit, auto-reload off; default 10).
- Stop line: JARVIS_GPU_RENTAL_STOP_USD (default 9). Spent so far = cap - balance.
- Exit 0: go. Exit 2: stop and ask the owner. Exit 1: the check itself failed.

The API key (RUNPOD_API_KEY, from the environment or .env) is sent only in the Authorization
header to RunPod, and is never printed or logged.

    uv run python -m scripts.train.pod_cost --hours 4 --rate 0.69
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from typing import Any

import httpx

from scripts.bench.config import REPO_ROOT

API = "https://api.runpod.io/v2"  # the legacy GraphQL endpoint answers 401 for v2-era keys
DISK_USD_PER_GB_HOUR = 0.10 / 730  # list price per GB-month, prorated; re-check on the day


def env_value(name: str, default: str | None = None) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    env = REPO_ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name and v.strip():
                return v.split("#")[0].strip().strip('"').strip("'")
    return default


def fetch_account(key: str) -> dict[str, Any]:
    """Balance (GET /v2/billing/balance, billing:read) and current spend rate (GET
    /v2/account/limits, account:read; storage included). Read-only."""
    h = {"Authorization": f"Bearer {key}"}
    out: dict[str, Any] = {}
    for path in ("/billing/balance", "/account/limits"):
        r = httpx.get(API + path, headers=h, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"RunPod API {path} returned HTTP {r.status_code}")  # no headers
        out[path] = r.json()
    bal = out["/billing/balance"]
    if bal.get("billingMode") != "PREPAID":
        raise RuntimeError(f"billing mode is {bal.get('billingMode')!r}, expected PREPAID")
    return {"clientBalance": bal["balanceAmount"],
            "currentSpendPerHr": out["/account/limits"]["spendRate"]["current"]}  # fmt: skip


def decide(
    hours: float, rate: float, disk_gb: float, cap: float, stop: float, account: dict[str, Any]
) -> dict[str, Any]:
    spent = round(cap - float(account["clientBalance"]), 2)
    running = float(account.get("currentSpendPerHr") or 0.0)
    estimate = round(hours * (rate + disk_gb * DISK_USD_PER_GB_HOUR), 2)
    after = round(spent + estimate, 2)
    go = running == 0.0 and after <= stop
    why = []
    if running:
        why.append(f"something is already running at ${running}/h")
    if after > stop:
        why.append(f"spent ${spent} + estimate ${estimate} = ${after} > stop line ${stop}")
    return {"go": go, "spent_usd": spent, "estimate_usd": estimate, "total_after_usd": after,
            "stop_usd": stop, "cap_usd": cap, "balance_usd": float(account["clientBalance"]),
            "running_usd_per_h": running, "why_stop": why}  # fmt: skip


def main(fetch: Callable[[str], dict[str, Any]] = fetch_account) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, required=True)
    ap.add_argument("--rate", type=float, required=True, help="GPU $/h for the chosen pod")
    ap.add_argument("--disk-gb", type=float, default=120)
    a = ap.parse_args()
    key = env_value("RUNPOD_API_KEY")
    if not key:
        print("RUNPOD_API_KEY is not set", file=sys.stderr)
        return 1
    cap = float(env_value("JARVIS_GPU_RENTAL_CAP_USD", "10") or 10)
    stop = float(env_value("JARVIS_GPU_RENTAL_STOP_USD", "9") or 9)
    try:
        account = fetch(key)
    except (httpx.HTTPError, RuntimeError, KeyError) as e:
        print(f"cost check failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    res = decide(a.hours, a.rate, a.disk_gb, cap, stop, account)
    print(json.dumps(res))
    if not res["go"]:
        print("STOP: ask the owner before renting.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

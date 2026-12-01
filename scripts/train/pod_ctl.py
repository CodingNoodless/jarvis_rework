"""Create, inspect and terminate the session's RunPod pod (API v2, D44). The API key
(RUNPOD_API_KEY) is sent only in the Authorization header and is never printed or logged; the
pod's own record is printed without its env (which holds the SSH public key only).

    uv run python -m scripts.train.pod_ctl price                       # 4090 list price (catalog)
    uv run python -m scripts.train.pod_ctl create --pubkey ~/.ssh/jarvis_pod.pub
    uv run python -m scripts.train.pod_ctl wait <id>                   # until RUNNING + direct SSH
    uv run python -m scripts.train.pod_ctl get <id>
    uv run python -m scripts.train.pod_ctl terminate <id>
    uv run python -m scripts.train.pod_ctl list
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from scripts.train.pod_cost import API, env_value

GPU_ID = "NVIDIA GeForce RTX 4090"
IMAGE = "runpod/pytorch:2.2.0-cu1281-torch2121-ubuntu2404"
NAME = "jarvis-session1"


def _client() -> httpx.Client:
    key = env_value("RUNPOD_API_KEY")
    if not key:
        raise SystemExit("RUNPOD_API_KEY is not set")
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {key}"}, timeout=60)


def _check(r: httpx.Response, what: str) -> Any:
    if r.status_code >= 300:
        body = r.text[:500] if "application/json" in r.headers.get("content-type", "") else ""
        raise SystemExit(f"{what}: HTTP {r.status_code} {body}")
    return r.json() if r.content else None


def _public(pod: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "name", "status", "cost", "cloud", "gpu", "image", "disk", "dataCenterId",
            "cudaVersion", "ssh", "runtime", "createdAt", "startedAt")  # fmt: skip
    return {k: pod.get(k) for k in keep}


def price() -> dict[str, Any]:
    with _client() as c:
        gpus = _check(c.get("/catalog/gpus"), "catalog")
    items = gpus.get("gpus", gpus) if isinstance(gpus, dict) else gpus
    g = next(x for x in items if x.get("id") == GPU_ID)
    return {"id": g["id"], "price": g.get("price"), "secure": g.get("secure"),
            "maxCount": g.get("maxCount")}  # fmt: skip


def create(pubkey: str, disk_gb: int = 120) -> dict[str, Any]:
    body = {
        "name": NAME, "image": IMAGE, "cloud": "SECURE",
        "gpu": {"id": GPU_ID, "count": 1, "minCudaVersion": "12.8"},
        "disk": disk_gb, "ports": ["22/tcp"],
        "env": {"PUBLIC_KEY": pubkey, "SSH_PUBLIC_KEY": pubkey},
    }  # fmt: skip
    with _client() as c:
        return _public(_check(c.post("/pods", json=body), "create"))


def get(pod_id: str) -> dict[str, Any]:
    with _client() as c:
        return _public(_check(c.get(f"/pods/{pod_id}"), "get"))


def wait(pod_id: str, timeout_s: int = 900) -> dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        p = get(pod_id)
        direct = (p.get("ssh") or {}).get("direct")
        print(f"[{int(time.time() - t0)} s] {p['status']} direct={'yes' if direct else 'no'}",
              flush=True)  # fmt: skip
        if p["status"] in ("ERROR", "EXITED", "TERMINATED"):
            raise SystemExit(f"pod is {p['status']}")
        if p["status"] == "RUNNING" and direct:
            return p
        time.sleep(10)
    raise SystemExit("pod not reachable in time")


def terminate(pod_id: str) -> dict[str, Any]:
    with _client() as c:
        r = c.delete(f"/pods/{pod_id}")
        _check(r, "terminate")
        after = c.get(f"/pods/{pod_id}")
    status = after.json().get("status") if after.status_code == 200 else None
    return {"terminate_http": r.status_code, "get_after_http": after.status_code,
            "status_after": status}  # fmt: skip


def list_pods() -> list[dict[str, Any]]:
    with _client() as c:
        data = _check(c.get("/pods"), "list")
    pods = data.get("pods", []) if isinstance(data, dict) else data
    return [{k: p.get(k) for k in ("id", "name", "status", "cost")} for p in pods]


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("price")
    sub.add_parser("list")
    c = sub.add_parser("create")
    c.add_argument("--pubkey", type=Path, required=True)
    for name in ("get", "wait", "terminate"):
        sub.add_parser(name).add_argument("id")
    a = ap.parse_args()
    if a.cmd == "price":
        out: Any = price()
    elif a.cmd == "list":
        out = list_pods()
    elif a.cmd == "create":
        out = create(a.pubkey.expanduser().read_text(encoding="utf-8").strip())
    elif a.cmd == "get":
        out = get(a.id)
    elif a.cmd == "wait":
        out = wait(a.id)
    else:
        out = terminate(a.id)
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()

"""Build the upload for a rented-GPU session: the committed repo (git archive of HEAD, so no
.env, no untracked files and no evals/hidden) plus the local sweeps the pod should judge, under
upload/sweeps/<run>/results.json. Refuses to build if anything forbidden slipped in.

    uv run python -m scripts.train.pack_bundle <out.tar.gz> <run_dir> [<run_dir> ...]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

from scripts.bench.config import REPO_ROOT

FORBIDDEN = ("evals/hidden", ".env", "CLAUDE.md", ".claude/")


def forbidden(name: str) -> bool:
    n = name.removeprefix("./")
    return any(n == f.rstrip("/") or n.startswith(f.rstrip("/") + "/") for f in FORBIDDEN) or (
        n.endswith((".gguf", ".safetensors", ".wav", ".flac"))
    )


def build(out: Path, runs: list[Path]) -> tuple[int, str]:
    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=REPO_ROOT,
                             capture_output=True, check=True).stdout  # fmt: skip
    with tarfile.open(fileobj=io.BytesIO(archive)) as src, tarfile.open(out, "w:gz") as dst:
        for m in src.getmembers():
            if forbidden(m.name):
                raise ValueError(f"refusing to pack {m.name}")
            dst.addfile(m, src.extractfile(m) if m.isfile() else None)
        for run in runs:
            dst.add(run / "results.json", arcname=f"upload/sweeps/{run.name}/results.json")
    data = out.read_bytes()
    with tarfile.open(out) as t:
        bad = [n for n in t.getnames() if forbidden(n)]
    if bad:
        raise ValueError(f"forbidden files in bundle: {bad}")
    return len(data), hashlib.sha256(data).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("runs", type=Path, nargs="+")
    a = ap.parse_args()
    size, sha = build(a.out, a.runs)
    print(f"{a.out} {size} bytes sha256 {sha}")


if __name__ == "__main__":
    main()

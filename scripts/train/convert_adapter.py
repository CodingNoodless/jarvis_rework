"""Convert a PEFT LoRA adapter to GGUF for `llama-server --lora`, with the converter from the same
pinned llama.cpp tag as the server (models.toml, b12843). Fetches that tag's source once into
%JARVIS_DATA_DIR%/bin/llama.cpp-src/<tag> and records its sha256.

Runs in the training venv:
    python scripts/train/convert_adapter.py <adapter_dir> <out.gguf> [--base <hf base dir>]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("JARVIS_DATA_DIR", r"D:\jarvis-data"))
BASE = DATA / "training" / "base" / "huihui-qwen3-4b-instruct-2507-abliterated"


def llamacpp_tag() -> str:
    with (REPO / "scripts" / "bench" / "models.toml").open("rb") as f:
        return tomllib.load(f)["llama_cpp"]["tag"]


def ensure_source(tag: str) -> Path:
    dest = DATA / "bin" / "llama.cpp-src" / tag
    if (dest / "convert_lora_to_gguf.py").exists():
        return dest
    url = f"https://github.com/ggml-org/llama.cpp/archive/refs/tags/{tag}.tar.gz"
    blob = urllib.request.urlopen(url, timeout=300).read()
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf.getmembers():
            parts = Path(m.name).parts[1:]  # drop the top folder
            if not parts or not (m.isfile() or m.isdir()):
                continue
            m.name = str(Path(*parts))
            tf.extract(m, dest, filter="data")
    (dest / "SOURCE.txt").write_text(
        f"{url}\nsha256 {hashlib.sha256(blob).hexdigest()}\n", encoding="utf-8"
    )
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("adapter", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--base", type=Path, default=BASE)
    ap.add_argument("--outtype", default="f16")
    a = ap.parse_args()
    src = ensure_source(llamacpp_tag())
    env = {**os.environ, "PYTHONPATH": str(src / "gguf-py")}
    cmd = [sys.executable, str(src / "convert_lora_to_gguf.py"), str(a.adapter),
           "--base", str(a.base), "--outfile", str(a.out), "--outtype", a.outtype]  # fmt: skip
    subprocess.run(cmd, check=True, env=env)
    print(a.out, a.out.stat().st_size)


if __name__ == "__main__":
    main()

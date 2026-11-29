"""Pinned downloads into JARVIS_DATA_DIR/models, with a sha256 manifest."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path
from typing import Any

from scripts.bench.config import BenchConfig, LLMCandidate, Paths, STTCandidate


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _load_manifest(paths: Paths) -> dict[str, Any]:
    if paths.manifest.exists():
        return json.loads(paths.manifest.read_text(encoding="utf-8"))
    return {}


def _save_manifest(paths: Paths, manifest: dict[str, Any]) -> None:
    paths.models.mkdir(parents=True, exist_ok=True)
    paths.manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")


def llm_path(paths: Paths, m: LLMCandidate) -> Path:
    return paths.models / "llm" / m.repo.replace("/", "__") / m.file


def stt_path(paths: Paths, s: STTCandidate) -> Path:
    return paths.models / "stt" / s.repo.replace("/", "__")


def fetch_llm(paths: Paths, m: LLMCandidate) -> Path:
    from huggingface_hub import hf_hub_download

    dest = llm_path(paths, m)
    manifest = _load_manifest(paths)
    if dest.exists() and manifest.get(m.id, {}).get("sha256"):
        return dest
    print(f"[download] {m.repo}/{m.file} @ {m.revision[:8]} ({m.size_gb} GB)")
    hf_hub_download(m.repo, m.file, revision=m.revision, local_dir=dest.parent)
    manifest[m.id] = {
        "repo": m.repo,
        "file": m.file,
        "revision": m.revision,
        "sha256": sha256_file(dest),
        "bytes": dest.stat().st_size,
    }
    _save_manifest(paths, manifest)
    return dest


def fetch_stt(paths: Paths, s: STTCandidate) -> Path:
    from huggingface_hub import snapshot_download

    dest = stt_path(paths, s)
    if (dest / "model.bin").exists():
        return dest
    print(f"[download] {s.repo} @ {s.revision[:8]}")
    snapshot_download(s.repo, revision=s.revision, local_dir=dest)
    manifest = _load_manifest(paths)
    manifest[f"stt:{s.id}"] = {
        "repo": s.repo,
        "revision": s.revision,
        "sha256_model_bin": sha256_file(dest / "model.bin"),
    }
    _save_manifest(paths, manifest)
    return dest


def _fetch_verified(url: str, dest: Path, sha256: str) -> Path:
    if dest.exists() and sha256_file(dest) == sha256:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[download] {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    got = sha256_file(tmp)
    if got != sha256:
        tmp.unlink()
        raise RuntimeError(f"sha256 mismatch for {url}: got {got}, expected {sha256}")
    tmp.replace(dest)
    return dest


def fetch_tts(paths: Paths, cfg: BenchConfig) -> dict[str, Path]:
    """Return {"voices": path, <variant id>: model path}."""
    base = cfg.tts.release_base
    root = paths.models / "kokoro"
    out = {
        "voices": _fetch_verified(
            f"{base}/{cfg.tts.voices_file}", root / cfg.tts.voices_file, cfg.tts.voices_sha256
        )
    }
    for v in cfg.tts.variant:
        out[v.id] = _fetch_verified(f"{base}/{v.file}", root / v.file, v.sha256)
    return out

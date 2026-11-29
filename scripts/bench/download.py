"""Pinned downloads into JARVIS_DATA_DIR/models, verified by sha256 and recorded in a manifest.

LLM and STT files are checked against the sha256 Hugging Face publishes for each LFS object at
the pinned revision; Kokoro files against the hashes pinned in models.toml.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path
from typing import Any

from scripts.bench.config import BenchConfig, LLMCandidate, Paths, STTCandidate


class HashMismatchError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_sha256(path: Path, expected: str) -> str:
    """Hash `path` and raise HashMismatchError unless it equals `expected`."""
    got = sha256_file(path)
    if got != expected.lower():
        raise HashMismatchError(f"sha256 mismatch for {path}: got {got}, expected {expected}")
    return got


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


def hub_lfs_hashes(repo: str, revision: str, files: list[str] | None = None) -> dict[str, str]:
    """{path: sha256} for the LFS files of `repo` at `revision` (all files if `files` is None)."""
    from huggingface_hub import HfApi
    from huggingface_hub.hf_api import RepoFile

    api = HfApi()
    if files is None:
        entries = api.list_repo_tree(repo, revision=revision, recursive=True)
    else:
        entries = api.get_paths_info(repo, files, revision=revision)
    return {e.path: e.lfs.sha256 for e in entries if isinstance(e, RepoFile) and e.lfs}


def _verified(manifest: dict[str, Any], key: str, revision: str) -> bool:
    entry = manifest.get(key, {})
    return bool(entry.get("verified")) and entry.get("revision") == revision


def fetch_llm(paths: Paths, m: LLMCandidate) -> Path:
    from huggingface_hub import hf_hub_download

    dest = llm_path(paths, m)
    manifest = _load_manifest(paths)
    if dest.exists() and _verified(manifest, m.id, m.revision):
        print(f"[ok] {m.id}: already verified")
        return dest
    expected = hub_lfs_hashes(m.repo, m.revision, [m.file])[m.file]
    if not dest.exists():
        print(f"[download] {m.repo}/{m.file} @ {m.revision[:8]} ({m.size_gb} GB)")
        hf_hub_download(m.repo, m.file, revision=m.revision, local_dir=dest.parent)
    try:
        got = check_sha256(dest, expected)
    except HashMismatchError:
        dest.unlink()
        raise
    manifest[m.id] = {
        "repo": m.repo,
        "file": m.file,
        "revision": m.revision,
        "sha256": got,
        "bytes": dest.stat().st_size,
        "verified": True,
    }
    _save_manifest(paths, manifest)
    print(f"[ok] {m.id}: sha256 {got[:16]}… matches the hub")
    return dest


def fetch_stt(paths: Paths, s: STTCandidate) -> Path:
    from huggingface_hub import snapshot_download

    dest = stt_path(paths, s)
    key = f"stt:{s.id}"
    manifest = _load_manifest(paths)
    if (dest / "model.bin").exists() and _verified(manifest, key, s.revision):
        print(f"[ok] {key}: already verified")
        return dest
    print(f"[download] {s.repo} @ {s.revision[:8]}")
    snapshot_download(s.repo, revision=s.revision, local_dir=dest)
    expected = hub_lfs_hashes(s.repo, s.revision)
    if "model.bin" not in expected:
        raise HashMismatchError(f"{s.repo}: no LFS hash for model.bin at {s.revision}")
    hashes = {name: check_sha256(dest / name, sha) for name, sha in sorted(expected.items())}
    manifest[key] = {
        "repo": s.repo,
        "revision": s.revision,
        "sha256": hashes,
        "verified": True,
    }
    _save_manifest(paths, manifest)
    print(f"[ok] {key}: {len(hashes)} LFS files match the hub")
    return dest


def _fetch_verified(url: str, dest: Path, sha256: str) -> Path:
    if dest.exists() and sha256_file(dest) == sha256:
        print(f"[ok] {dest.name}: sha256 matches the pin")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[download] {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    try:
        check_sha256(tmp, sha256)
    except HashMismatchError:
        tmp.unlink()
        raise
    tmp.replace(dest)
    print(f"[ok] {dest.name}: sha256 matches the pin")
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

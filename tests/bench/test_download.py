from pathlib import Path

import pytest

from scripts.bench.download import HashMismatchError, check_sha256


def test_check_sha256_accepts_match(tmp_path: Path) -> None:
    import hashlib

    p = tmp_path / "f.bin"
    p.write_bytes(b"jarvis")
    expected = hashlib.sha256(b"jarvis").hexdigest()
    assert check_sha256(p, expected.upper()) == expected


def test_check_sha256_rejects_mismatch(tmp_path: Path) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"jarvis")
    with pytest.raises(HashMismatchError):
        check_sha256(p, "0" * 64)

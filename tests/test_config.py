"""Settings load from env and from a `.env` shaped like `.env.example`."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.config import DEFAULT_DATA_DIR, Settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_defaults_load_without_env() -> None:
    s = Settings()
    assert s.env == "development"
    assert s.consultant_api_key is None
    assert s.data_dir == Path(DEFAULT_DATA_DIR)
    assert s.tts_voice == "en_GB-northern_english_male-medium"  # D34


def test_env_example_parses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copy(REPO_ROOT / ".env.example", tmp_path / ".env")
    monkeypatch.chdir(tmp_path)
    s = Settings()
    assert s.llm_fast_url.startswith("http://")
    assert s.consultant_monthly_cap_usd == 20
    assert s.consultant_task_cap_usd == 1
    assert s.consultant_api_key is None


def test_env_var_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_CONSULTANT_API_KEY", "sk-test")
    monkeypatch.setenv("JARVIS_ENV", "production")
    s = Settings()
    assert s.env == "production"
    assert s.consultant_api_key is not None
    assert s.consultant_api_key.get_secret_value() == "sk-test"
    assert "sk-test" not in repr(s)


def test_negative_cap_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_CONSULTANT_MONTHLY_CAP_USD", "-1")
    with pytest.raises(ValueError, match="greater than or equal"):
        Settings()


def test_data_dir_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    assert Settings().data_dir == tmp_path


def test_voice_paths_resolve_under_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(Path("X:/data")))
    s = Settings()
    assert s.data_path(s.fast_model) == Path("X:/data") / s.fast_model
    assert s.piper_voice_path() == (
        Path("X:/data/models/piper/en/en_GB/northern_english_male/medium")
        / "en_GB-northern_english_male-medium.onnx"
    )
    assert s.audio_input_device is None
    assert s.guard_actions is True  # D54
    assert s.followup_s == 8.0


def test_empty_device_means_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUDIO_INPUT_DEVICE", "")
    assert Settings().audio_input_device is None

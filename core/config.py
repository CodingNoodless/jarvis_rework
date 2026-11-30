"""Typed settings loaded from the environment and `.env`."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DATA_DIR = r"D:\jarvis-data"
"""Heavy data (weights, recordings, databases, bench output). Override with JARVIS_DATA_DIR."""


class Settings(BaseSettings):
    """Process-wide configuration. Every key is read with the `JARVIS_` prefix."""

    model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    data_dir: Path = Path(DEFAULT_DATA_DIR)

    llm_fast_url: str = "http://127.0.0.1:8081/v1"
    llm_main_url: str = "http://127.0.0.1:8082/v1"

    # Default voice behind the TTS interface (D34): a Piper voice name, rhasspy/piper-voices.
    tts_voice: str = "en_GB-northern_english_male-medium"

    consultant_api_key: SecretStr | None = None
    consultant_monthly_cap_usd: float = Field(default=20.0, ge=0)
    consultant_task_cap_usd: float = Field(default=1.0, ge=0)

    @field_validator("data_dir", mode="after")
    @classmethod
    def _expand_data_dir(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator("consultant_api_key", mode="before")
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        return None if value == "" else value


def get_settings() -> Settings:
    """Load settings from the environment and `.env`."""
    return Settings()

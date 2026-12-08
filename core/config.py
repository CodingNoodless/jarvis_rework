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

    # --- Voice loop (D55). Model paths are relative to data_dir unless absolute. ---------------
    # Fast model: adapter v3 merged into the 2507 base, Q4_K_M (D54).
    fast_model: Path = Path("training/session3/fast-v3-merged.Q4_K_M.gguf")
    llama_cpp_tag: str = "b12843"
    fast_ctx: int = 8192
    persona_file: Path = Path("persona/persona.md")  # repo-relative
    reply_max_tokens: int = Field(default=1024, ge=16)
    reply_temperature: float = Field(default=0.7, ge=0)
    # Guard (D39) on the live path; `guard_actions` is D53's extension, on per D54.
    guard_opening_tokens: int = Field(default=20, ge=1)
    guard_actions: bool = True

    audio_input_device: str | None = None  # name substring or index; None = system default
    audio_output_device: str | None = None
    stt_model: Path = Path("models/stt/Systran__faster-whisper-small.en")  # D26
    stt_compute_type: str = "int8_float16"
    vad_threshold: float = Field(default=0.5, gt=0, lt=1)
    vad_end_silence_ms: int = Field(default=150, ge=32)  # the budget's end-of-speech stage
    wake_model: Path = Path("models/wakeword/oww-v0.5.1/hey_jarvis_v0.1.onnx")  # D55: v0
    wake_threshold: float = Field(default=0.3, gt=0, lt=1)  # O44 recording: 21 of 23 vs 20 at 0.5
    followup_s: float = Field(default=8.0, ge=0)
    # owner, 2026-12-03: keep turn transcripts locally (under data_dir/conversations, never
    # committed), the start of Phase 2's conversation log
    log_transcripts: bool = True
    # the launcher (D61): audio profiles in priority order as JSON (empty = launcher.profiles
    # defaults: glasses, Rode + EarPods, Rode + WH-1000XM5, speakers with barge-in off), and the
    # local time of the evening summary
    audio_profiles: str = ""
    # starter tools (D65)
    home_location: str = ""  # weather when no place is named ("Fremont, CA"); .env only
    tavily_api_key: SecretStr | None = None
    web_search_monthly_cap: int = Field(default=1000, ge=0)  # Tavily's free tier; never past it
    web_search_warn_at: int = Field(default=800, ge=0)
    # the phone web client (D66): gateway inside the voice process, 127.0.0.1 only; reached
    # through `tailscale serve` (never Funnel). The phone may use tools up to this tier.
    gateway_enabled: bool = True
    gateway_port: int = 8765
    phone_max_tier: int = 1
    # O59 diagnostic: save each phone utterance (16 kHz WAV + transcript) under
    # <data_dir>/debug/phone/. Off by default; local only; delete after the diagnosis.
    phone_debug_audio: bool = False
    daily_summary_at: str = "21:00"

    consultant_api_key: SecretStr | None = None
    consultant_monthly_cap_usd: float = Field(default=20.0, ge=0)
    consultant_task_cap_usd: float = Field(default=1.0, ge=0)
    # Doses and safety limits go to the consultant (D58). The model and effort are swappable.
    consultant_model: str = "claude-opus-5-5"
    consultant_effort: Literal["low", "medium", "high"] = "low"
    consultant_timeout_s: float = Field(default=15.0, gt=0)
    # Names stripped from every brief, comma-separated (the owner's and family's names).
    consultant_strip_names: str = ""
    consult_doses: bool = True  # route dose and safety-limit questions to the consultant (D58)
    consult_facts: bool = True  # D60: single-answer facts to the consultant
    consult_turn_cap_usd: float = Field(default=0.25, gt=0)  # per voice consult

    @field_validator("data_dir", mode="after")
    @classmethod
    def _expand_data_dir(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator(
        "consultant_api_key",
        "tavily_api_key",
        "audio_input_device",
        "audio_output_device",
        mode="before",
    )
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        return None if value == "" else value

    def data_path(self, p: Path) -> Path:
        """`p` under data_dir unless it is absolute."""
        return p if p.is_absolute() else self.data_dir / p

    def piper_voice_path(self) -> Path:
        """The Piper voice file for `tts_voice`, laid out as in rhasspy/piper-voices."""
        lang, speaker, quality = self.tts_voice.split("-", 2)
        family = lang.split("_")[0]
        return (
            self.data_dir
            / "models"
            / "piper"
            / family
            / lang
            / speaker
            / quality
            / (f"{self.tts_voice}.onnx")
        )


def get_settings() -> Settings:
    """Load settings from the environment and `.env`."""
    return Settings()

"""Benchmark configuration: candidates from models.toml, paths from JARVIS_DATA_DIR."""

from __future__ import annotations

import tomllib
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from core.config import get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "scripts" / "bench" / "templates"
MODELS_TOML = Path(__file__).with_name("models.toml")
EVALS_DIR = REPO_ROOT / "evals"
DOCS_BENCH_DIR = REPO_ROOT / "docs" / "benchmarks"

# Budget values for stages that are not built yet (VAD end-of-speech, gateway transport).
EOS_BUDGET_MS = 150.0
TRANSPORT_BUDGET_MS = 100.0
TOTAL_BUDGET_MS = 800.0
FAST_FIRST_TOKEN_BUDGET_MS = 250.0
MAIN_MIN_GEN_TOKS = 8.0
# Resident fast model (D37, superseding D25's qwen3-4b-abliterated).
FAST_MODEL_ID = "huihui-qwen3-4b-instruct-2507-abliterated"


class LlamaCppConfig(BaseModel):
    tag: str
    ctx: int
    cache_type_k: str
    cache_type_v: str
    flash_attn: str
    fit_target_mib: int


class LLMCandidate(BaseModel):
    id: str
    role: Literal["fast", "main", "smoke"]
    repo: str
    file: str
    revision: str
    size_gb: float
    # Jinja file in scripts/bench/templates/ replacing the GGUF's embedded chat template
    # (some GGUFs ship templates that drop the tools list).
    chat_template: str | None = None
    # llama-server --threads (D31 caps the 30B at 4 while the voice stack is resident).
    threads: int | None = None

    def template_args(self) -> tuple[str, ...]:
        if self.chat_template is None:
            return ()
        return ("--chat-template-file", str(TEMPLATES_DIR / self.chat_template))

    def server_extra_args(self) -> tuple[str, ...]:
        """Flags the Core would start this model with: template override and thread cap."""
        threads = ("--threads", str(self.threads)) if self.threads else ()
        return (*self.template_args(), *threads)


class STTCandidate(BaseModel):
    id: str
    repo: str
    revision: str
    compute_type: str


class TTSVariant(BaseModel):
    id: str
    file: str
    sha256: str


class TTSConfig(BaseModel):
    release_base: str
    voice: str
    lang: str
    voices_file: str
    voices_sha256: str
    variant: list[TTSVariant]


class BenchConfig(BaseModel):
    llama_cpp: LlamaCppConfig
    llm: list[LLMCandidate]
    stt: list[STTCandidate]
    tts: TTSConfig

    def llms(self, role: str) -> list[LLMCandidate]:
        return [m for m in self.llm if m.role == role]


class Paths(BaseModel):
    """Every on-disk location the harness touches, rooted at JARVIS_DATA_DIR."""

    data_dir: Path

    @property
    def models(self) -> Path:
        return self.data_dir / "models"

    @property
    def manifest(self) -> Path:
        return self.models / "manifest.json"

    @property
    def bench(self) -> Path:
        return self.data_dir / "bench"

    @property
    def stt_clips(self) -> Path:
        return self.data_dir / "fixtures" / "stt"

    def llama_cpp_dir(self, tag: str) -> Path:
        return self.data_dir / "bin" / "llama.cpp" / tag

    def new_run_dir(self, label: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        run = self.bench / f"{stamp}-{label}"
        run.mkdir(parents=True, exist_ok=False)
        return run


def load_config(path: Path = MODELS_TOML) -> BenchConfig:
    with path.open("rb") as f:
        return BenchConfig.model_validate(tomllib.load(f))


def get_paths(data_dir: Path | None = None) -> Paths:
    return Paths(data_dir=data_dir or get_settings().data_dir)

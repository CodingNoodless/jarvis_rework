"""Shared data types for the swappable interfaces.

Audio types are frozen dataclasses: they move per frame on the hot path, so they skip validation.
Messages and tool/consultant payloads are pydantic models.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

# --- Audio (hot path) -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """A chunk of 16-bit little-endian PCM audio."""

    pcm: bytes
    sample_rate: int
    channels: int = 1
    ts_ms: float = 0.0
    """Capture time of the first sample (sources) on core.telemetry.now_ms; 0 if unknown."""


@dataclass(frozen=True, slots=True)
class Transcript:
    """An STT result. Partials stream with `is_final=False`; one final closes the utterance."""

    text: str
    is_final: bool
    start_ms: float
    end_ms: float
    confidence: float | None = None


class VADEventKind(StrEnum):
    SPEECH_START = "speech_start"
    SPEECH_END = "speech_end"


@dataclass(frozen=True, slots=True)
class VADEvent:
    kind: VADEventKind
    ts_ms: float


@dataclass(frozen=True, slots=True)
class WakeEvent:
    score: float
    ts_ms: float


@dataclass(frozen=True, slots=True)
class Span:
    """One timed stage of a request (core.telemetry). Times are ms on core.telemetry.now_ms."""

    name: str
    request_id: str
    start_ms: float
    end_ms: float

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms


# --- Untrusted content ------------------------------------------------------------------------


class UntrustedText(BaseModel):
    """Text from the web, email, documents or cloud models.

    It is data only: it can never issue commands or raise a permission tier.
    """

    model_config = ConfigDict(frozen=True)

    text: str
    source: str


# --- LLM --------------------------------------------------------------------------------------


class ToolSpec(BaseModel):
    """A tool the model may propose calling (JSON Schema parameters)."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    parameters: dict[str, JsonValue] = Field(default_factory=dict)


class ToolCallProposal(BaseModel):
    """A tool call proposed by a model. Only the dispatcher executes it."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    """One message. An assistant message may carry the tool calls it proposed; a tool message
    answers one of them by `tool_call_id`."""

    model_config = ConfigDict(frozen=True)

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: tuple[ToolCallProposal, ...] = ()


class ToolResult(BaseModel):
    """What the dispatcher returns for one proposed call. `content` goes back to the model."""

    model_config = ConfigDict(frozen=True)

    call_id: str
    name: str
    ok: bool
    content: str
    error: str | None = None


class GenerationParams(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    stop: tuple[str, ...] = ()


class LLMChunk(BaseModel):
    """One streamed piece of a model response."""

    model_config = ConfigDict(frozen=True)

    text_delta: str = ""
    tool_calls: tuple[ToolCallProposal, ...] = ()
    finish_reason: Literal["stop", "length", "tool_calls"] | None = None
    tool_call_started: bool = False
    """Set once, on the first streamed piece of a tool call (complete calls come at the end)."""


class ProviderHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    model: str | None = None
    detail: str | None = None


# --- Cloud consultant -------------------------------------------------------------------------


class ConsultBrief(BaseModel):
    """A self-contained brief. Personal data is excluded unless explicitly allowed."""

    model_config = ConfigDict(frozen=True)

    goal: str
    context: str = ""
    constraints: tuple[str, ...] = ()
    success_criteria: tuple[str, ...] = ()
    allow_personal_data: bool = False
    max_cost_usd: float = Field(gt=0)


class ConsultResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    content: UntrustedText
    cost_usd: float = Field(ge=0)
    provider: str
    model: str
    request_id: str
    declined: bool = False  # the provider declined (its content rules, not ours)
    input_tokens: int = 0
    output_tokens: int = 0
    first_text_ms: float | None = None  # request sent -> first answer text
    total_ms: float | None = None


class SpendReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    month_to_date_usd: float = Field(ge=0)
    monthly_cap_usd: float = Field(ge=0)

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.monthly_cap_usd - self.month_to_date_usd)

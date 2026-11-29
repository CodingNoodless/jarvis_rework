"""Swappable interfaces. Business logic depends on these, never on vendor SDKs."""

from core.interfaces.consultant import CloudConsultant
from core.interfaces.llm import LLMProvider
from core.interfaces.speech import STT, TTS, VAD, WakeWord
from core.interfaces.types import (
    AudioFrame,
    ChatMessage,
    ConsultBrief,
    ConsultResult,
    GenerationParams,
    LLMChunk,
    ProviderHealth,
    SpendReport,
    ToolCallProposal,
    ToolSpec,
    Transcript,
    UntrustedText,
    VADEvent,
    VADEventKind,
    WakeEvent,
)

__all__ = [
    "STT",
    "TTS",
    "VAD",
    "AudioFrame",
    "ChatMessage",
    "CloudConsultant",
    "ConsultBrief",
    "ConsultResult",
    "GenerationParams",
    "LLMChunk",
    "LLMProvider",
    "ProviderHealth",
    "SpendReport",
    "ToolCallProposal",
    "ToolSpec",
    "Transcript",
    "UntrustedText",
    "VADEvent",
    "VADEventKind",
    "WakeEvent",
    "WakeWord",
]

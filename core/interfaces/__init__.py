"""Swappable interfaces. Business logic depends on these, never on vendor SDKs.

Lifecycle rule for every implementation: open one long-lived client or loaded model at
construction and reuse it for every call. Never create HTTP or model clients per request; on
Windows a new httpx client alone costs ~300 ms, more than the whole first-token budget.
"""

from core.interfaces.audio import AudioSink, AudioSource
from core.interfaces.consultant import CloudConsultant
from core.interfaces.dispatch import ToolDispatcher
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
    Span,
    SpendReport,
    ToolCallProposal,
    ToolResult,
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
    "AudioSink",
    "AudioSource",
    "ChatMessage",
    "CloudConsultant",
    "ConsultBrief",
    "ConsultResult",
    "GenerationParams",
    "LLMChunk",
    "LLMProvider",
    "ProviderHealth",
    "Span",
    "SpendReport",
    "ToolCallProposal",
    "ToolDispatcher",
    "ToolResult",
    "ToolSpec",
    "Transcript",
    "UntrustedText",
    "VADEvent",
    "VADEventKind",
    "WakeEvent",
    "WakeWord",
]

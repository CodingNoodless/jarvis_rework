"""Minimal fakes must satisfy every interface, statically and at runtime."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence

import pytest
from pydantic import ValidationError

from core.interfaces import (
    STT,
    TTS,
    VAD,
    AudioFrame,
    ChatMessage,
    CloudConsultant,
    ConsultBrief,
    ConsultResult,
    GenerationParams,
    LLMChunk,
    LLMProvider,
    ProviderHealth,
    SpendReport,
    ToolCallProposal,
    ToolSpec,
    Transcript,
    UntrustedText,
    VADEvent,
    VADEventKind,
    WakeEvent,
    WakeWord,
)


class FakeLLM:
    name = "fake"

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        tools: Sequence[ToolSpec] = (),
        params: GenerationParams | None = None,
    ) -> AsyncIterator[LLMChunk]:
        yield LLMChunk(text_delta="Will do, sir.")
        if tools:
            call = ToolCallProposal(id="c1", name=tools[0].name, arguments={"x": 1})
            yield LLMChunk(tool_calls=(call,), finish_reason="tool_calls")
        else:
            yield LLMChunk(finish_reason="stop")

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, model="fake-1")


class FakeSTT:
    async def transcribe_stream(
        self, audio: AsyncIterator[AudioFrame]
    ) -> AsyncIterator[Transcript]:
        n = 0
        async for _ in audio:
            n += 1
            yield Transcript(text="partial", is_final=False, start_ms=0, end_ms=n)
        yield Transcript(text="lights off", is_final=True, start_ms=0, end_ms=n)

    async def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        return Transcript(text="lights off", is_final=True, start_ms=0, end_ms=0)


class FakeTTS:
    sample_rate = 24_000

    def __init__(self) -> None:
        self.cancelled = False

    async def synthesize(self, text: str, *, voice: str | None = None) -> AsyncIterator[AudioFrame]:
        yield AudioFrame(pcm=text.encode(), sample_rate=self.sample_rate)

    async def synthesize_stream(
        self, text: AsyncIterator[str], *, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        async for piece in text:
            if self.cancelled:
                return
            yield AudioFrame(pcm=piece.encode(), sample_rate=self.sample_rate)

    async def cancel(self) -> None:
        self.cancelled = True


class FakeVAD:
    frame_ms = 32

    def process(self, frame: AudioFrame) -> VADEvent | None:
        return VADEvent(VADEventKind.SPEECH_START, frame.ts_ms) if frame.pcm else None

    def reset(self) -> None:
        pass


class FakeWakeWord:
    phrase = "jarvis"

    def process(self, frame: AudioFrame) -> WakeEvent | None:
        return WakeEvent(score=0.9, ts_ms=frame.ts_ms) if frame.pcm else None

    def reset(self) -> None:
        pass


class FakeConsultant:
    async def consult(
        self, brief: ConsultBrief, *, on_text: Callable[[str], None] | None = None
    ) -> ConsultResult:
        return ConsultResult(
            content=UntrustedText(text="answer", source="cloud:fake"),
            cost_usd=0.01,
            provider="fake",
            model="fake-1",
            request_id="r1",
        )

    async def spend(self) -> SpendReport:
        return SpendReport(month_to_date_usd=0.01, monthly_cap_usd=20)


# Static conformance: pyright fails here if a fake drifts from its interface.
_llm: LLMProvider = FakeLLM()
_stt: STT = FakeSTT()
_tts: TTS = FakeTTS()
_vad: VAD = FakeVAD()
_wake: WakeWord = FakeWakeWord()
_consultant: CloudConsultant = FakeConsultant()


@pytest.mark.parametrize(
    ("impl", "protocol"),
    [
        (FakeLLM(), LLMProvider),
        (FakeSTT(), STT),
        (FakeTTS(), TTS),
        (FakeVAD(), VAD),
        (FakeWakeWord(), WakeWord),
        (FakeConsultant(), CloudConsultant),
    ],
)
def test_fakes_satisfy_protocols_at_runtime(impl: object, protocol: type) -> None:
    assert isinstance(impl, protocol)


def test_object_without_methods_is_not_an_llm() -> None:
    assert not isinstance(object(), LLMProvider)


async def test_llm_streams_text_then_tool_proposal() -> None:
    tool = ToolSpec(name="lights", description="Set lights")
    chunks = [
        c
        async for c in FakeLLM().stream_chat([ChatMessage(role="user", content="hi")], tools=[tool])
    ]
    assert chunks[0].text_delta == "Will do, sir."
    assert chunks[-1].finish_reason == "tool_calls"
    assert chunks[-1].tool_calls[0].name == "lights"


async def test_stt_stream_ends_with_one_final() -> None:
    async def frames() -> AsyncIterator[AudioFrame]:
        for i in range(3):
            yield AudioFrame(pcm=b"\x00\x00", sample_rate=16_000, ts_ms=i * 32)

    results = [t async for t in FakeSTT().transcribe_stream(frames())]
    assert [t.is_final for t in results] == [False, False, False, True]


async def test_tts_cancel_stops_stream() -> None:
    tts = FakeTTS()

    async def text() -> AsyncIterator[str]:
        yield "Good "
        await tts.cancel()
        yield "evening"

    frames = [f async for f in tts.synthesize_stream(text())]
    assert [f.pcm for f in frames] == [b"Good "]


def test_audio_frame_is_immutable() -> None:
    frame = AudioFrame(pcm=b"", sample_rate=16_000)
    with pytest.raises(AttributeError):
        frame.sample_rate = 8_000  # type: ignore[misc]


def test_consult_brief_defaults_strip_personal_data() -> None:
    brief = ConsultBrief(goal="Prove a lemma", max_cost_usd=0.5)
    assert brief.allow_personal_data is False


def test_consult_brief_requires_positive_cost_cap() -> None:
    with pytest.raises(ValidationError):
        ConsultBrief(goal="x", max_cost_usd=0)


async def test_consultant_returns_untrusted_content() -> None:
    result = await FakeConsultant().consult(ConsultBrief(goal="x", max_cost_usd=1))
    assert isinstance(result.content, UntrustedText)


def test_spend_report_remaining_never_negative() -> None:
    assert SpendReport(month_to_date_usd=25, monthly_cap_usd=20).remaining_usd == 0.0

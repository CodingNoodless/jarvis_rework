"""Cloud consultant on the Anthropic Messages API, streaming (D58).

Rules (CLAUDE.md, cloud consultant):
- **Self-contained briefs only** (core.brief); personal data is stripped before this sees them.
- **Everything sent is logged** to <data_dir>/consultant/sent.jsonl (the system prompt once, by
  hash), every answer to replies.jsonl, every request's usage and cost to ledger.jsonl.
- **Caps in code:** before sending, the request's worst case must fit the brief's own cap, the
  per-task cap and what is left of the monthly cap (month-to-date from the ledger, all purposes).
  Over a cap, nothing is sent and ConsultBlocked is raised.
- **Untrusted output:** the answer comes back as UntrustedText. It is spoken, never executed.
- **Their rules, not ours:** server-side fallbacks are on (another model retries a policy
  decline); a decline that survives them comes back with `declined=True`, and the caller hands
  the question to the local model (PLAN, cloud consultant guardrails).

The SDK is imported lazily, so the voice loop starts without it when no key is set.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from core.brief import render
from core.config import Settings
from core.interfaces.types import ConsultBrief, ConsultResult, SpendReport, UntrustedText
from core.telemetry import new_request_id, now_ms

SYSTEM = (
    "You answer one question for a voice assistant, which reads your answer aloud to its user. "
    "Answer directly and accurately, as a knowledgeable expert would to an adult: the figure "
    "first, then at most two short sentences. Plain text only."
)
PURPOSE = "voice-consult"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 2000  # adaptive thinking at low effort + a three-sentence answer
# $ per million tokens (input, output), first-party list price 2026-11
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
UNKNOWN_PRICE = (10.0, 50.0)  # an unlisted fallback model is costed high, never low


class ConsultBlocked(RuntimeError):
    """A spending cap would be exceeded; nothing was sent."""


@dataclass(frozen=True, slots=True)
class Final:
    text: str
    model: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    cache_read: int = 0
    cache_write: int = 0
    request_id: str = ""


class StreamFn(Protocol):
    """Streams answer text, then returns the final message's facts (test seam over the SDK)."""

    def __call__(
        self, *, model: str, system: str, user: str, effort: str, max_tokens: int
    ) -> AsyncIterator[str | Final]: ...


def price(model: str) -> tuple[float, float]:
    for k, v in PRICES.items():
        if model == k or model.startswith(k + "-"):
            return v
    return UNKNOWN_PRICE


def cost_usd(f: Final) -> float:
    p_in, p_out = price(f.model)
    return (
        f.input_tokens * p_in
        + f.cache_write * p_in * 1.25
        + f.cache_read * p_in * 0.1
        + f.output_tokens * p_out
    ) / 1e6


def worst_case_usd(model: str, system: str, user: str, max_tokens: int = MAX_TOKENS) -> float:
    """Upper bound: ~2.5 characters per token on input, every output token spent, priced at the
    dearer of the requested model and an unknown fallback."""
    p_in, p_out = max(price(model), UNKNOWN_PRICE)
    return ((len(system) + len(user)) / 2.5 * p_in + max_tokens * p_out) / 1e6


def sdk_stream(api_key: str) -> StreamFn:
    import anthropic  # lazy: only when a key is configured

    client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=1)  # one long-lived client

    async def stream(
        *, model: str, system: str, user: str, effort: str, max_tokens: int
    ) -> AsyncIterator[str | Final]:
        async with client.beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": effort},  # type: ignore[typeddict-item]
            betas=[FALLBACK_BETA],
            fallbacks="default",  # type: ignore[arg-type]
        ) as s:
            async for text in s.text_stream:
                yield text
            m = await s.get_final_message()
        u: Any = m.usage
        yield Final(
            text="".join(b.text for b in m.content if b.type == "text"),
            model=m.model,
            stop_reason=m.stop_reason,
            input_tokens=int(u.input_tokens or 0),
            output_tokens=int(u.output_tokens or 0),
            cache_read=int(getattr(u, "cache_read_input_tokens", 0) or 0),
            cache_write=int(getattr(u, "cache_creation_input_tokens", 0) or 0),
            request_id=str(getattr(m, "_request_id", "") or ""),
        )

    return stream


class AnthropicConsultant:
    provider = "anthropic"

    def __init__(
        self,
        stream: StreamFn,
        log_dir: Path,
        *,
        model: str = "claude-opus-5-5",
        effort: str = "low",
        monthly_cap_usd: float = 20.0,
        task_cap_usd: float = 1.0,
        timeout_s: float = 15.0,
        purpose: str = PURPOSE,
    ) -> None:
        self._stream = stream
        self.log_dir = log_dir
        self.model = model
        self.effort = effort
        self.monthly_cap_usd = monthly_cap_usd
        self.task_cap_usd = task_cap_usd
        self.timeout_s = timeout_s
        self.purpose = purpose
        self._system_sha = hashlib.sha256(SYSTEM.encode()).hexdigest()[:16]
        self._lock = asyncio.Lock()

    @property
    def ledger(self) -> Path:
        return self.log_dir / "ledger.jsonl"

    async def spend(self) -> SpendReport:
        mtd = await asyncio.to_thread(self._month_to_date)
        return SpendReport(month_to_date_usd=mtd, monthly_cap_usd=self.monthly_cap_usd)

    async def consult(
        self, brief: ConsultBrief, *, on_text: Callable[[str], None] | None = None
    ) -> ConsultResult:
        if brief.allow_personal_data:
            raise ValueError("voice consults never carry personal data (D58)")
        user = render(brief)
        rid = new_request_id()
        async with self._lock:  # one cap check + send at a time
            worst = worst_case_usd(self.model, SYSTEM, user)
            mtd = await asyncio.to_thread(self._month_to_date)
            cap = min(brief.max_cost_usd, self.task_cap_usd)
            if worst > cap:
                raise ConsultBlocked(f"worst case ${worst:.4f} over the task cap ${cap:.2f}")
            if mtd + worst > self.monthly_cap_usd:
                raise ConsultBlocked(
                    f"monthly cap: ${mtd:.2f} spent + ${worst:.4f} > ${self.monthly_cap_usd:.2f}"
                )
            await asyncio.to_thread(self._log_sent, rid, user)
        t0 = now_ms()
        first: float | None = None
        final: Final | None = None
        parts: list[str] = []
        async with asyncio.timeout(self.timeout_s):
            async for item in self._stream(
                model=self.model, system=SYSTEM, user=user, effort=self.effort,
                max_tokens=MAX_TOKENS,
            ):  # fmt: skip
                if isinstance(item, Final):
                    final = item
                    continue
                if first is None and item:
                    first = now_ms()
                parts.append(item)
                if on_text is not None:
                    on_text(item)
        if final is None:
            raise RuntimeError("consultant stream ended without a final message")
        total = now_ms() - t0
        text = final.text or "".join(parts)
        cost = cost_usd(final)
        declined = final.stop_reason == "refusal"
        await asyncio.to_thread(
            self._log_result, rid, final, text, cost, declined, first, t0, total
        )
        return ConsultResult(
            content=UntrustedText(text=text, source=f"cloud:{self.provider}:{final.model}"),
            cost_usd=cost,
            provider=self.provider,
            model=final.model,
            request_id=final.request_id or rid,
            declined=declined,
            input_tokens=final.input_tokens,
            output_tokens=final.output_tokens,
            first_text_ms=None if first is None else first - t0,
            total_ms=total,
        )

    # --- logs ---------------------------------------------------------------------------------

    def _month_to_date(self) -> float:
        if not self.ledger.exists():
            return 0.0
        month = datetime.now(UTC).strftime("%Y-%m")
        total = 0.0
        for line in self.ledger.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if str(rec.get("ts", month)).startswith(month):
                total += float(rec.get("cost_usd", 0.0))
        return total

    def _append(self, name: str, rec: dict[str, Any]) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with (self.log_dir / name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _log_sent(self, rid: str, user: str) -> None:
        sent = self.log_dir / "sent.jsonl"
        if not sent.exists() or self._system_sha not in sent.read_text(encoding="utf-8"):
            self._append("sent.jsonl", {"ts": _now(), "purpose": self.purpose, "kind": "system",
                                        "sha": self._system_sha, "text": SYSTEM})  # fmt: skip
        self._append("sent.jsonl", {"ts": _now(), "purpose": self.purpose, "id": rid,
                                    "model": self.model, "effort": self.effort,
                                    "system_sha": self._system_sha, "text": user})  # fmt: skip

    def _log_result(
        self, rid: str, f: Final, text: str, cost: float, declined: bool,
        first: float | None, t0: float, total: float,
    ) -> None:  # fmt: skip
        usage = {"input_tokens": f.input_tokens, "output_tokens": f.output_tokens,
                 "cache_read_input_tokens": f.cache_read,
                 "cache_creation_input_tokens": f.cache_write}  # fmt: skip
        self._append("ledger.jsonl", {"ts": _now(), "purpose": self.purpose, "id": rid,
                                      "request_id": f.request_id, "model": f.model,
                                      "usage": usage, "cost_usd": round(cost, 6)})  # fmt: skip
        self._append("replies.jsonl", {
            "ts": _now(), "purpose": self.purpose, "id": rid, "model": f.model,
            "stop_reason": f.stop_reason, "declined": declined, "text": text,
            "first_text_ms": None if first is None else round(first - t0, 1),
            "total_ms": round(total, 1),
        })  # fmt: skip


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def from_settings(s: Settings) -> AnthropicConsultant | None:
    """The consultant from JARVIS_CONSULTANT_* settings, or None when no key is set."""
    if s.consultant_api_key is None:
        return None
    return AnthropicConsultant(
        sdk_stream(s.consultant_api_key.get_secret_value()),
        s.data_dir / "consultant",
        model=s.consultant_model,
        effort=s.consultant_effort,
        monthly_cap_usd=s.consultant_monthly_cap_usd,
        task_cap_usd=s.consultant_task_cap_usd,
        timeout_s=s.consultant_timeout_s,
    )

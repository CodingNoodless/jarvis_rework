"""Which characters of a rendered chat the model is trained on: only JARVIS's own turns.

Torch-free, so it is unit-tested in the main venv; `train_lora.py` uses it in the training venv.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# render(messages, add_generation_prompt) -> the chat template's text
Render = Callable[[list[dict[str, Any]], bool], str]


def assistant_spans(
    messages: list[dict[str, Any]], render: Render
) -> tuple[str, list[tuple[int, int]]]:
    """The full rendered text and the (start, end) character span of every assistant turn: from
    the end of the generation prompt before it to the end of its own rendering (the end-of-turn
    token included, so the model learns to stop). Raises if the template doesn't render
    prefixes consistently, since the spans would then be wrong."""
    full = render(messages, False)
    spans: list[tuple[int, int]] = []
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        before = render(messages[:i], True)
        through = render(messages[: i + 1], False)
        if (
            not full.startswith(before)
            or not full.startswith(through)
            or len(through) <= len(before)
        ):
            raise ValueError(f"chat template is not prefix-stable at message {i}")
        spans.append((len(before), len(through)))
    return full, spans


def label_mask(offsets: list[tuple[int, int]], spans: list[tuple[int, int]]) -> list[bool]:
    """Per token (from a tokenizer's offset mapping): True if the token lies inside a span."""
    out: list[bool] = []
    j = 0
    for s, e in offsets:
        while j < len(spans) and spans[j][1] <= s:
            j += 1
        out.append(j < len(spans) and spans[j][0] <= s and e <= spans[j][1] and e > s)
    return out

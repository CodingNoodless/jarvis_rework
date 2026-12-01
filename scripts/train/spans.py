"""Training samples rendered exactly as the fast model serves them, with loss on JARVIS's reply
only.

One sample per assistant turn: the prompt as llama-server renders it at that point (history and
generation prompt, thinking off) followed by the reply the model should generate. The Qwen3
template (embedded in the GGUF and in the base repo alike) renders a *final* assistant turn with
an empty `<think>\\n\\n</think>\\n\\n` wrapper that the served model never generates (the
generation prompt ends at `assistant\\n` and replies start directly), and drops that wrapper
from turns in the history. So the wrapper is removed from the target; otherwise the LoRA would
teach the model to emit empty think blocks.

Torch-free, so it is unit-tested in the main venv; `train_lora.py` uses it in the training venv.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# render(messages, add_generation_prompt) -> the chat template's text, thinking off
Render = Callable[[list[dict[str, Any]], bool], str]
EMPTY_THINK = "<think>\n\n</think>\n\n"
END_OF_TURN = "<|im_end|>"


def turn_samples(messages: list[dict[str, Any]], render: Render) -> list[tuple[str, int, int]]:
    """(text, start, end) per assistant turn: `text[start:end]` is the reply the model must
    generate, through its end-of-turn token. Raises if the template doesn't render the prompt
    as a prefix of the turn, since the sample would then not match serving."""
    out: list[tuple[str, int, int]] = []
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        prompt = render(messages[:i], True)
        through = render(messages[: i + 1], False)
        if not through.startswith(prompt):
            raise ValueError(f"chat template is not prefix-stable at message {i}")
        reply = through[len(prompt) :]
        reply = reply.removeprefix(EMPTY_THINK)
        cut = reply.find(END_OF_TURN)
        reply = reply[: cut + len(END_OF_TURN)] if cut >= 0 else reply.rstrip()
        if not reply.strip():
            raise ValueError(f"empty reply at message {i}")
        out.append((prompt + reply, len(prompt), len(prompt) + len(reply)))
    return out


def label_mask(offsets: list[tuple[int, int]], start: int, end: int) -> list[bool]:
    """Per token (from a tokenizer's offset mapping): True if the token lies in [start, end)."""
    return [start <= s and e <= end and e > s for s, e in offsets]

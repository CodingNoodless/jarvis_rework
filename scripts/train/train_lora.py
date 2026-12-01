"""Step 5 of the LoRA session: train the persona LoRA (D43) on the filtered examples.

Runs in the training venv (scripts/train/requirements.txt). Loss is on JARVIS's turns only
(spans.py). Each example is rendered with the same chat template, system prompt and tools the
fast model serves with.

    python scripts/train/train_lora.py --data train.jsonl --out <adapter_dir>       # pod: bf16 LoRA
    python scripts/train/train_lora.py ... --qlora --seq 512 --max-steps 10         # 2060 dry run
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

import torch
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.train.spans import label_mask, turn_samples

DATA = Path(os.environ.get("JARVIS_DATA_DIR", r"D:\jarvis-data"))
BASE = DATA / "training" / "base" / "huihui-qwen3-4b-instruct-2507-abliterated"
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def encode(tok: Any, ex: dict[str, Any], seq: int) -> list[dict[str, list[int]]] | None:
    """One sample per assistant turn, as served (spans.py); None if any is longer than `seq`
    (never truncate: a cut example teaches a cut reply)."""

    def render(msgs: list[dict[str, Any]], gen: bool) -> str:
        return tok.apply_chat_template(
            msgs, tools=ex["tools"], tokenize=False, add_generation_prompt=gen,
            enable_thinking=False,
        )  # fmt: skip

    out: list[dict[str, list[int]]] = []
    for text, start, end in turn_samples(ex["messages"], render):
        enc = tok(text, add_special_tokens=False, return_offsets_mapping=True)
        if len(enc["input_ids"]) > seq:
            return None
        mask = label_mask(enc["offset_mapping"], start, end)
        ids = enc["input_ids"]
        labels = [t if m else -100 for t, m in zip(ids, mask, strict=True)]
        out.append({"input_ids": ids, "labels": labels})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--base", type=Path, default=BASE)
    ap.add_argument("--seq", type=int, default=2048)
    ap.add_argument("--epochs", type=float, default=3.0)
    ap.add_argument("--max-steps", type=int, default=0, help="stop after this many (dry run)")
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--qlora", action="store_true", help="4-bit base, fp16 (the 2060)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--system-file",
        type=Path,
        help="serve-time system prompt to train under (replaces each example's)",
    )
    a = ap.parse_args()
    torch.manual_seed(a.seed)
    rng = random.Random(a.seed)

    tok = AutoTokenizer.from_pretrained(a.base)
    rows = [json.loads(line) for line in a.data.read_text(encoding="utf-8").splitlines() if line]
    if a.system_file:  # e.g. session 1 data (persona v0.3) trained under persona v0.4
        system = a.system_file.read_text(encoding="utf-8")
        for ex in rows:
            if ex["messages"] and ex["messages"][0]["role"] == "system":
                ex["messages"][0] = {"role": "system", "content": system}
    data, too_long = [], 0
    for ex in rows:
        es = encode(tok, ex, a.seq)
        if es is None:
            too_long += 1
            continue
        data += [e for e in es if any(x != -100 for x in e["labels"])]
    lens = sorted(len(e["input_ids"]) for e in data)
    print(json.dumps({"examples": len(rows) - too_long, "samples": len(data), "too_long": too_long,
                      "tokens": sum(lens), "len_p50": lens[len(lens) // 2] if lens else 0,
                      "len_max": lens[-1] if lens else 0}), flush=True)  # fmt: skip

    bf16 = not a.qlora and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 else torch.float16
    kw: dict[str, Any] = {"dtype": dtype, "device_map": {"": 0}, "attn_implementation": "sdpa"}
    if a.qlora:
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.float16,
        )  # fmt: skip
    model = AutoModelForCausalLM.from_pretrained(a.base, **kw)
    if a.qlora:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    else:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.05, target_modules=TARGETS,
        task_type="CAUSAL_LM",
    ))  # fmt: skip
    params = [p for p in model.parameters() if p.requires_grad]
    if a.qlora:
        import bitsandbytes as bnb

        opt: torch.optim.Optimizer = bnb.optim.PagedAdamW8bit(params, lr=a.lr)
    else:
        opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.0)
    steps_total = math.ceil(len(data) * a.epochs / a.grad_accum)
    if a.max_steps:
        steps_total = min(steps_total, a.max_steps)
    warm = max(1, steps_total // 20)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / warm) * max(
        0.0, 0.5 * (1 + math.cos(math.pi * min(1.0, s / max(1, steps_total))))))  # fmt: skip
    scaler = torch.amp.GradScaler("cuda", enabled=not bf16 and not a.qlora)
    model.train()
    log: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    step, micro, tokens = 0, 0, 0
    order: list[int] = []
    while step < steps_total:
        if not order:
            order = list(range(len(data)))
            rng.shuffle(order)
        e = data[order.pop()]
        ids = torch.tensor([e["input_ids"]], device=0)
        labels = torch.tensor([e["labels"]], device=0)
        with torch.autocast("cuda", dtype=dtype, enabled=not a.qlora):
            loss = model(input_ids=ids, labels=labels).loss / a.grad_accum
        scaler.scale(loss).backward()
        micro += 1
        tokens += ids.shape[1]
        if micro % a.grad_accum == 0:
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            scaler.step(opt)
            scaler.update()
            opt.zero_grad(set_to_none=True)
            sched.step()
            step += 1
            el = time.perf_counter() - t0
            rec = {"step": step, "of": steps_total, "loss": round(float(loss) * a.grad_accum, 4),
                   "lr": sched.get_last_lr()[0], "tok_s": round(tokens / el, 1),
                   "eta_min": round(el / step * (steps_total - step) / 60, 1)}  # fmt: skip
            log.append(rec)
            if step % 5 == 0 or step == steps_total:
                print(json.dumps(rec), flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(a.out)
    (a.out / "train-log.json").write_text(json.dumps({
        "args": {k: str(v) for k, v in vars(a).items()}, "bf16": bf16, "examples": len(data),
        "too_long": too_long, "steps": step, "minutes": round((time.perf_counter() - t0) / 60, 2),
        "peak_reserved_mib": torch.cuda.max_memory_reserved() // 2**20, "log": log,
    }, indent=2), encoding="utf-8")  # fmt: skip
    print(a.out)


if __name__ == "__main__":
    main()

"""QLoRA smoke test on the local GPU (O26 step 1): does a persona LoRA on the fast model's base
fit in VRAM, and how fast does it train? Records the answer for the Night Shift too.

Runs in the training venv (scripts/train/requirements.txt), never the Core venv:

    %JARVIS_DATA_DIR%\\training\\.venv\\Scripts\\python scripts/train/qlora_smoke.py

The text is filler built from the persona (loss is not the point): every sequence is packed to
the full length, so memory is the worst case for that length. The whole run stops at
--cap-min minutes. Stop the voice stack first: live voice wins the GPU.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

DATA = Path(os.environ.get("JARVIS_DATA_DIR", r"D:\jarvis-data"))
BASE = DATA / "training" / "base" / "huihui-qwen3-4b-instruct-2507-abliterated"
REPO = Path(__file__).resolve().parents[2]
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def gpu_used_mib() -> int:
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return int(out.stdout.split()[0])


def batches(tok: AutoTokenizer, seq: int, n: int) -> list[torch.Tensor]:
    persona = (REPO / "persona" / "persona.md").read_text(encoding="utf-8")
    turn = [
        {"role": "system", "content": persona},
        {"role": "user", "content": "Explain how a pin-tumbler lock works, in detail."},
        {"role": "assistant", "content": "Certainly, sir. " + persona},
    ]
    text = tok.apply_chat_template(turn, tokenize=False)  # type: ignore[attr-defined]
    ids: list[int] = tok(text, add_special_tokens=False)["input_ids"]  # type: ignore[operator]
    stream = (ids * (seq * n // len(ids) + 2))[: seq * n]
    return [torch.tensor([stream[i * seq : (i + 1) * seq]]) for i in range(n)]


def run(seq: int, steps: int, rank: int, cap_s: float, t_start: float) -> dict[str, object]:
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    desktop = gpu_used_mib()
    tok = AutoTokenizer.from_pretrained(BASE)
    t0 = time.perf_counter()
    model = AutoModelForCausalLM.from_pretrained(
        BASE,
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.float16,  # Turing: no bf16
        ),
        dtype=torch.float16,
        device_map={"": 0},
        attn_implementation="sdpa",  # no FlashAttention 2 on sm_75
    )
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    model = get_peft_model(
        model,
        LoraConfig(r=rank, lora_alpha=2 * rank, lora_dropout=0.05, target_modules=TARGETS,
                   task_type="CAUSAL_LM"),
    )  # fmt: skip
    load_s = time.perf_counter() - t0
    loaded_mib = gpu_used_mib()
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    import bitsandbytes as bnb

    opt = bnb.optim.PagedAdamW8bit([p for p in model.parameters() if p.requires_grad], lr=2e-4)
    data = batches(tok, seq, steps)
    model.train()
    step_s: list[float] = []
    losses: list[float] = []
    peak_smi = loaded_mib
    stopped = None
    for i, x in enumerate(data):
        if time.perf_counter() - t_start > cap_s:
            stopped = f"time cap after {i} steps"
            break
        x = x.to(0)
        torch.cuda.synchronize()
        t = time.perf_counter()
        loss = model(input_ids=x, labels=x).loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        step_s.append(time.perf_counter() - t)
        losses.append(float(loss))
        if i % 5 == 0:
            peak_smi = max(peak_smi, gpu_used_mib())
            print(f"seq {seq} step {i + 1}/{steps} {step_s[-1]:.2f}s loss {losses[-1]:.3f}",
                  flush=True)  # fmt: skip
    warm = step_s[2:] or step_s
    mean = sum(warm) / len(warm)
    out = {
        "seq": seq,
        "rank": rank,
        "steps_done": len(step_s),
        "stopped": stopped,
        "load_s": round(load_s, 1),
        "trainable_params": trainable,
        "desktop_mib_before": desktop,
        "gpu_mib_after_load": loaded_mib,
        "gpu_mib_peak_smi": peak_smi,
        "torch_peak_alloc_mib": torch.cuda.max_memory_allocated() // 2**20,
        "torch_peak_reserved_mib": torch.cuda.max_memory_reserved() // 2**20,
        "step_s_mean": round(mean, 3),
        "tokens_per_s": round(seq / mean, 1),
        "loss_first_last": [round(losses[0], 3), round(losses[-1], 3)] if losses else None,
    }
    del model, opt
    torch.cuda.empty_cache()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seqs", type=int, nargs="+", default=[1024, 512])
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--cap-min", type=float, default=30.0)
    a = ap.parse_args()
    t_start = time.perf_counter()
    gpu = torch.cuda.get_device_properties(0)
    report: dict[str, object] = {
        "gpu": gpu.name,
        "gpu_total_mib": gpu.total_memory // 2**20,
        "torch": torch.__version__,
        "base": BASE.name,
        "runs": [],
    }
    runs: list[dict[str, object]] = report["runs"]  # type: ignore[assignment]
    for seq in a.seqs:
        try:
            runs.append(run(seq, a.steps, a.rank, a.cap_min * 60, t_start))
        except torch.OutOfMemoryError as e:
            runs.append({"seq": seq, "rank": a.rank, "error": "OOM", "detail": str(e)[:300]})
            torch.cuda.empty_cache()
        print(json.dumps(runs[-1]), flush=True)
        if time.perf_counter() - t_start > a.cap_min * 60:
            break
    report["wall_min"] = round((time.perf_counter() - t_start) / 60, 1)
    out = DATA / "training" / "smoke" / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()

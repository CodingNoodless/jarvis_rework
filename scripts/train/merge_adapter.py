"""Merge a PEFT LoRA adapter into the fast model's base weights and quantize the result to the
same quant as the served fast model (Q4_K_M), so the voice path pays no per-token LoRA cost.
`llama-server --lora` added 65 ms to the cached first token on the RTX 2060 (141 → 206 ms
median, session 2026-12-01-05); a merged model costs the same as the base.

Runs in the training venv (torch + peft + transformers), with the converter from the pinned
llama.cpp source (convert_adapter.ensure_source) and llama-quantize from the given bin dir:

    python scripts/train/merge_adapter.py <adapter_dir> <out.gguf> --quantize <llama-quantize>
        [--base <hf base dir>] [--type Q4_K_M] [--keep-f16]

Intermediates (merged HF weights, f16 GGUF) go next to <out.gguf> and are removed afterwards.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.train.convert_adapter import BASE, ensure_source, llamacpp_tag


def merge_hf(adapter: Path, base: Path, out_dir: Path) -> None:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM

    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.bfloat16)
    merged = PeftModel.from_pretrained(model, adapter).merge_and_unload()
    merged.save_pretrained(out_dir, safe_serialization=True)
    # The base's tokenizer files verbatim: transformers 5 re-saves without vocab.json and
    # merges.txt, and the GGUF converter then misdetects the BPE vocab.
    for f in base.iterdir():
        weights = f.suffix == ".safetensors" or f.name == "model.safetensors.index.json"
        if f.is_file() and not weights and f.name not in ("config.json", "README.md", "LICENSE"):
            shutil.copy2(f, out_dir / f.name)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("adapter", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--quantize", type=Path, required=True, help="path to llama-quantize")
    ap.add_argument("--base", type=Path, default=BASE)
    ap.add_argument("--type", default="Q4_K_M")
    ap.add_argument("--keep-f16", action="store_true")
    a = ap.parse_args()
    src = ensure_source(llamacpp_tag())
    work = a.out.parent / f"{a.out.stem}-merge-tmp"
    hf_dir, f16 = work / "hf", work / "model-f16.gguf"
    work.mkdir(parents=True, exist_ok=True)
    merge_hf(a.adapter, a.base, hf_dir)
    env = {**os.environ, "PYTHONPATH": str(src / "gguf-py")}
    subprocess.run([sys.executable, str(src / "convert_hf_to_gguf.py"), str(hf_dir),
                    "--outfile", str(f16), "--outtype", "f16"], check=True, env=env)  # fmt: skip
    subprocess.run([str(a.quantize), str(f16), str(a.out), a.type], check=True)
    if a.keep_f16:
        shutil.move(str(f16), a.out.with_suffix(".f16.gguf"))
    shutil.rmtree(work)
    print(a.out, a.out.stat().st_size)


if __name__ == "__main__":
    main()

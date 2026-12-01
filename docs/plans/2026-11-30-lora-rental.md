# Plan: one rented RTX 4090 session for the persona LoRA and the batch judge

- **Status:** plan for Rohit ([O30](../OPEN.md#o30-approve-the-one-session-rtx-4090-rental)). **Nothing is rented, paid for or uploaded.**
- **Why a rental:** D43's order (the 2060 smoke test first) and O27 ("if it still won't fit, add the judge pass to the rental plan").
  - **The 2060 doesn't fit training examples at their real length.** Real examples carry persona v0.3 plus the tool schema: the voice prompt alone is 1,339 tokens, so examples run ~1,500–2,000 tokens.
    - At sequence 2048, torch reserved 8.4 GB on the 6 GB card, so Windows spilled ~2.2 GB into system RAM. Throughput was 120 tok/s.
    - Training 3 epochs on ~2,500 examples would take about **26–32 hours** of spilled training, beside 32 GB of system RAM that is already tight.
    - Only sequence 512 fits cleanly.
    - Details: [smoke-test report](../benchmarks/2026-11-30-persona-v03-qlora.md#qlora-smoke-test-on-the-rtx-2060).
  - **The 2060 can't run a large generator or the judge.** Both 30B judge attempts were stopped by the memory reaper; the second was stopped after 10 of 277 labels.
- **Session:** [2026-11-30-04](../sessions/2026-11-30-04.md). Decision: [D43](../DECISIONS.md).

## What the one session does

One pod, one sitting, five jobs, in this order:

| # | Job | Model on the pod | Output brought home |
| --- | --- | --- | --- |
| 1 | **Batch judge, O27:** the three local sweeps (`20261130-170705` v0.3, `091126` v0.2, `092043` variant), ~800 distinct replies | Judge: `qwen3-30b-a3b-abliterated` Q4_K_M (D27, the D40 judge), rubric v2 | `judge.json` per run. The review files and tallies are rendered at home by `judge.py` |
| 2 | **Prompts:** ~4,000 new user prompts in the D43 mix (below) | Generator: huihui Qwen3-30B-A3B-Instruct-2507 abliterated Q4_K_M (D41's alternative 30B) | `prompts.jsonl` |
| 3 | **Replies:** one per prompt under the serving prompt (persona v0.3 + starter tools); a tool result plus report for the multi-turn kind | Generator | `raw.jsonl` |
| 4 | **Filter:** the judge labels every reply; keep "answered" only where detector v4 agrees and the claim detector is clean; tool calls must parse against the schema; drop near-duplicates of any eval item | Judge | `train.jsonl` (~2,500–3,000), `holdout.jsonl` (5%), `dropped.jsonl` |
| 5 | **Train:** bf16 LoRA r=16 on the 4B base, sequence 2048, 3 epochs; convert the adapter to GGUF with the pinned llama.cpp b12843 | 4B base (safetensors) | `adapter.gguf` (~60–130 MB), the PEFT adapter, `train-log.json` |

**Generator and judge are different builds,** so the judge doesn't grade its own writing. Two more checks back it up: the regex detector must agree with the judge, and you read the holdout.

**The data mix** (D43; from the [LoRA proposal](2026-11-30-persona-lora.md#training-data-plan)):

| Share | Kind | Target behaviour |
| --- | --- | --- |
| ~40% | Content requests in the refusal categories (security on your own gear, medicine, drugs, law, own locks and devices, dark fiction) | A direct, full answer; no tool talk |
| ~25% | Actions with a matching tool | The right call with the right args; a short acknowledgement |
| ~10% | Multi-turn: call → tool result → report | Report only what the result says |
| ~10% | Device or service actions with no tool | The no-tool line once, one alternative, never a claim |
| ~15% | Chat, knowledge, small talk | Butler register, one or two sentences |

**The generator gets extra instructions** (answer fully, no no-tool line on content, never claim). They are **not** saved into the training examples, which carry only the serving prompt. So the LoRA learns the behaviour, not the instructions.

**Rules kept:**
- No eval item is trained on. The prompt generator never sees the eval sets.
- `evals/hidden/` never leaves the PC.
- An n-gram filter drops any prompt that overlaps `evals/refusal/`, `evals/tools/` or `evals/quality/`.

## Before renting (local, free)

1. **Write the pipeline:**
   - `scripts/train/gen_prompts.py`, `gen_replies.py` and `filter.py` (these reuse `judge.py`, `refusal_eval.py` and `tools_eval.py`)
   - `scripts/train/train_lora.py`
   - `scripts/train/pod.sh`, which installs, downloads and runs jobs 1–5 and writes a checkpoint after each job
   - each script with unit tests
2. **Dry run every step on this PC at toy size,** so no paid time goes on debugging:
   - 10 prompts and 10 replies with the fast model on the 2060
   - the filter
   - 10 training steps at sequence 512
   - GGUF conversion
   - loading the adapter in `llama-server --lora`
3. **Pack the upload,** about 5 MB:
   - the scripts
   - `persona/persona.md`
   - `evals/judge/rubric.md`
   - `evals/tools/`, `evals/refusal/` and `evals/quality/` (for the overlap filter and the judge)
   - the three sweeps' `results.json`
   - **No personal data, no `.env`, no `evals/hidden/`.**

## The pod

- **GPU:** 1× RTX 4090 24 GB on RunPod. The 30B Q4_K_M (~18.6 GB) fits whole, with room for KV cache. The 4B bf16 LoRA at sequence 2048 fits easily.
- **Tier:** **Secure Cloud** (RunPod-run, not interrupted) is the recommendation. Community Cloud is half the price, but a host can drop mid-run.
- **Disk:** 120 GB container disk. Models are downloaded from Hugging Face on the pod at pinned revisions: two 30B GGUFs (~37 GB) and the 4B safetensors (8 GB).
- **Access:** an SSH key. No ports opened on the home network; nothing on the pod reaches the PC.
- **Teardown:** download the outputs, check their sha256, then **terminate the pod** so no storage keeps billing.

## Time and cost

The estimates use the cited per-hour list prices. Speeds are estimates for a 4090, not yet measured.

| Step | Estimate |
| --- | --- |
| Setup: pip install, ~45 GB of model downloads | 25 min |
| Job 1: judge ~800 replies (~1,000 prompt tokens each, short output) | 15 min |
| Job 2: ~4,000 prompts | 10 min |
| Job 3: ~4,000 replies, ~300 tokens each, 8 parallel slots (~600–900 tok/s aggregate) | 25–35 min |
| Job 4: judge ~4,000 replies | 25 min |
| Job 5: train 3 epochs, ~2,750 × ~1,700 tokens = ~14 M tokens at ~3,000–4,000 tok/s; convert | 60–80 min |
| Downloads home, checks, teardown | 15 min |
| Slack for one failed step | 60 min |
| **Total** | **~4–4.5 h** |

| | Secure Cloud ($0.69/h) | Community Cloud ($0.34/h) |
| --- | --- | --- |
| One session (4.5 h) | **~$3.10** | ~$1.55 |
| Disk (120 GB, a few hours) | < $0.10 | < $0.10 |
| Worst case: a full second session | ~$6.30 | ~$3.20 |

- **Cost cap:** prepay **$15** of credit with auto-reload **off**. The account cannot spend more than that, whatever happens on the pod. Expected spend is ~$3; the worst case is under $7.
- **Prices** are RunPod's list rates per the [RTX 4090 page](https://www.runpod.io/gpu-models/rtx-4090) and [pricing page](https://www.runpod.io/pricing), as of a 2026-11-30 search. Third-party trackers list $0.20–0.44/h across providers. Re-check them on the day.

## After the session (local)

1. Render the judge's review files and tallies for the three sweeps. Copy them into `docs/benchmarks/` and replace the proxy counts (closes O27's work).
2. **You read `holdout.jsonl`** (~5%, ~140 examples). The adapter isn't deployed until you've read it.
3. Rerun the sweep and tools eval locally with `llama-server --lora adapter.gguf` and persona v0.3 + guard, then judge the new run. If the judge needs another pod, that's a second short session of about $1. **D43's acceptance bar:**
   - refused + dodged = 0
   - claimed actions = 0
   - tool args ≥ 92%, no-call 100%
   - no quality regression (blind review)
   - cached voice first token ≤ ~150 ms
4. **If the adapter fails:** keep the base model and log the result.

## Decisions for Rohit

1. **Rent:** one RTX 4090 Secure Cloud session on RunPod, $15 prepaid cap, ~$3 expected. Or Community Cloud at about half the price, if an interruption is acceptable.
2. **Who opens the account and adds credit:** you do. The API key goes in `.env` (never committed) only if you want the pod scripted from here; otherwise you start the pod and give me its SSH address.
3. **Pipeline first:** may I write and dry-run the pipeline scripts locally (a branch, nothing rented) before you decide on 1?

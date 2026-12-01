# Plan: RunPod session 1, one RTX 4090 for the persona LoRA, the batch judge and the 30B reruns

- **Status:** pipeline built and dry-run locally ([session 2026-11-30-05](../sessions/2026-11-30-05.md)). **Nothing is rented.** Waiting on Rohit's go ([O30](../OPEN.md#o30-approve-the-one-session-rtx-4090-rental)).
- **Decisions:** [D43](../DECISIONS.md) (the LoRA in Phase 1), [D44](../DECISIONS.md) (stay on the 2060 + 32 GB; heavy batch jobs go to rented GPUs; the 30B reruns move here).
- **Why a rental:**
  - **The 2060 doesn't fit real training examples.** At sequence 2048 it spills ~2.2 GB of VRAM into system RAM and runs at 120–132 tok/s, so 3 epochs would take ~26–32 h ([smoke test](../benchmarks/2026-11-30-persona-v03-qlora.md#qlora-smoke-test-on-the-rtx-2060)).
  - **The 30B judge can't run beside the desktop.** It was reaped twice (O27).

## Spend limits (owner's rule)

- **Account:** prepaid credit **$10**, auto-reload off.
- **Stop line:** before any session, `uv run python -m scripts.train.pod_cost --hours H --rate R` reads the balance and current spend rate (read-only, RunPod API v2). It exits 2 (**stop and ask Rohit**) if the spend so far plus the estimate would pass **$9**, or if anything is already running.
- **Today's check:** balance $10.00, nothing running. A 4 h Secure Cloud session (4090 at $0.69/h plus 120 GB disk) estimates **$2.83**, so the total after is $2.83, under $9. The key is never printed or logged.

## What session 1 does

Run by `scripts/train/pod_run.sh` on the pod. Each job writes a done-marker, so a rerun resumes after the last finished job. Models load once per block:

| Block | Model served (`-np 6`) | Jobs | Brought home |
| --- | --- | --- | --- |
| Setup | — | Build llama.cpp b12843 (CUDA, sm_89; source sha256 pinned); main and training venvs (locked); download both 30B GGUFs (sha256 checked against the local manifest) and the 4B base | logs |
| A | Judge: `qwen3-30b-a3b-abliterated` (D27 / D40) | **O27:** judge the three local sweeps (`170705` v0.3, `091126` v0.2, `092043` variant). **D41 rerun 1:** the D27 30B persona v0.3 + guard sweep (5 seeds × 0.7 / 0.3, tools eval), *if time* | `judge.json` ×3, rerun `results.json` |
| B | Generator: huihui 30B-A3B-Instruct-2507 abliterated | ~4,000 prompts (`gen_prompts`); replies (`gen_replies`, 6 workers). **D41 rerun 2:** the alternative 30B sweep, *if time* | `prompts.jsonl`, `raw.jsonl`, rerun `results.json` |
| C | Judge again | Filter (`filter`, judge + detector v4 + claim + schema checks, 5% holdout); judge the 30B rerun sweeps | `train.jsonl`, `holdout.jsonl` + `holdout.md`, `dropped.jsonl`, `filter-stats.json`, rerun `judge.json` |
| D | — | Train a bf16 LoRA r=16 on the 4B base at sequence 2048 (3 epochs; 2 if training starts late); convert to GGUF | `adapter/`, `adapter.gguf` (~66 MB), `train.log` |

**Data rules:**
- The data mix, the teacher notes and the holdout are as in the [LoRA proposal](2026-11-30-persona-lora.md#training-data-plan); the code is in `scripts/train/mix.py`.
- The generator and the judge are different builds.
- Prompts near any eval item are dropped (`overlap.py`: a shared 5-word run, or Jaccard ≥ 0.5). Every eval prompt is caught by its own filter (tested).

**What goes up:**
- `pack_bundle.py` uploads `git archive HEAD` plus the three sweeps' `results.json`: 0.7 MB in the dry run.
- It refuses `evals/hidden/`, `.env`, `CLAUDE.md`, `.claude/` and model files (tested). `evals/hidden/` isn't tracked, so it can't be archived anyway.

## Dry run on this PC (done, 2026-11-30)

The fast model stood in for both 30Bs. Every step ran end to end:

| Step | Result |
| --- | --- |
| Prompts | 20 asked: 20 kept, 2 dropped (duplicates or eval-near), all five kinds in their shares; 12 s |
| Replies | 20 with 2 workers, incl. multi-turn (tool call → fake result → report); 20 s |
| Filter | 16 kept, 4 dropped: 2 "I have no tool" on content (detector v4), 1 judged refused, 1 judged dodged; 1 chat prompt that called a tool. Holdout split per kind; `holdout.md` rendered |
| 30B-rerun path | `pod_session sweep` (1 seed, 3 items) → `judge` (51 replies) → `render` (tally + review file): works |
| Train | QLoRA, 3 steps: 11 examples became 12 per-turn samples, **p50 1,388 tokens, max 1,632**, 132 tok/s on the 2060 |
| Convert | `convert_lora_to_gguf.py` from the pinned b12843 source: 504 tensors, 66 MB, 7 s |
| Serve | `llama-server --lora adapter.gguf` loads it (scale 1.0); the timer request gave a correct `set_timer` call |
| Bundle | 0.7 MB, no forbidden files |
| Spend check | Read-only API v2 call: go, $2.83 estimate |

**Bugs the dry run caught** (fixed before any paid time):
1. **The Qwen3 template wraps a final assistant turn in an empty `<think></think>`** that the served model never generates. Training on whole rendered chats would have taught it to emit think blocks and would have mis-masked multi-turn examples. The trainer now builds one sample per assistant turn, exactly as served, with the wrapper removed.
2. The legacy RunPod GraphQL endpoint answers 401 for this key. The spend check now uses API v2 (`/v2/billing/balance`, `/v2/account/limits`).
3. The fake weather result could say "light rain" with a 0% chance of rain.

**Not testable here:** `pod_run.sh` itself (Linux; syntax-checked only) and the CUDA build on the pod. Its first minutes on the pod are the test. Every step after setup is the same Python that ran here.

## Time and cost: under the 4 h limit

Speeds on a 4090 are estimates. Token counts come from the dry run.

| Step | Estimate | Running total |
| --- | --- | --- |
| Setup: llama.cpp build ∥ venvs ∥ ~45 GB of downloads | 25 min | 25 |
| A: load; O27 judge ~900 distinct replies | 2 + 12 min | 39 |
| A: D27 30B rerun sweep (200 refusal turns + retries, 42 tools) | 12 min | 51 |
| B: load; 4,000 prompts | 2 + 10 min | 63 |
| B: 4,000 replies (~300 tokens, 6 slots) | 30 min | 93 |
| B: alternative 30B rerun sweep | 12 min | 105 |
| C: load; filter (judge ~4,000) | 2 + 25 min | 132 |
| C: judge both rerun sweeps (~900) | 10 min | 142 |
| D: train 3 epochs: ~2,750 examples × ~1.1 samples × ~1,400 tokens ≈ 4.2 M tokens/epoch, 12.7 M at 3,000–4,000 tok/s | 55–70 min | 197–212 |
| Convert, pack, download home, sha256, terminate | 15 min | 212–227 |
| **Total** | | **~3.5–3.8 h** |

**Slack is ~15–30 minutes. Drop rules are built into `pod_run.sh`:**
- The D27 rerun starts only before minute 70.
- The alternative rerun starts only before minute 150.
- Training uses 2 epochs instead of 3 if it starts after minute 165.
- If the clock reaches 4 h, I stop the run and terminate the pod. The done-markers let a second session pick up where it stopped, after a new cost check.

**If the 30B reruns are dropped, we lose:**
- The judged refusal, dodge and claim numbers for the main model (D27) under persona v0.3 + guard. O14's 30B row stays at the old persona v0.1 numbers (48% / 50%, detector v2), so we don't know how the background model behaves now.
- The alternative-30B comparison that would decide whether the main model should switch to the 2507 build (O14 step b).
- Neither blocks the LoRA. Both can run in a later session for about $0.50.

**Cost:**

| | Secure Cloud ($0.69/h) | Community Cloud ($0.34/h) |
| --- | --- | --- |
| Session 1 (4 h ceiling, incl. disk) | **$2.83** | ~$1.43 |
| Worst case: a second session to finish | +$2.83 | +$1.43 |
| Total, worst case | **$5.66, under the $9 stop line** | ~$2.86 |

- Prices: RunPod list rates per the [RTX 4090 page](https://www.runpod.io/gpu-models/rtx-4090) and [pricing page](https://www.runpod.io/pricing), searched 2026-11-30. The cost check re-reads the real balance before every session.

## The pod

- **Spec:** 1× RTX 4090 24 GB, Secure Cloud recommended (not interrupted), 120 GB container disk, a PyTorch/CUDA devel image (it needs `nvcc` and `cmake` to build llama.cpp).
- **Access:** SSH key; nothing on the home network is opened.
- **Starting it:** you start it from the console, or I start it with the API (`POST /v2/pods`; needs the `pods:write` scope; untested until go).
- **Teardown:** download `session1-out.tgz`, check its sha256, then **terminate** (`DELETE /v2/pods/{id}` or the console) so no disk keeps billing.

## After the session (local)

1. `pod_session render` for each judged sweep, then copy the review files into `docs/benchmarks/` and replace the proxy counts (O27's work).
2. **You read `holdout.md`** (~5%). The adapter isn't deployed until you have.
3. Run the local sweep with `llama-server --lora adapter.gguf` + persona v0.3 + guard, judged. **D43's acceptance bar:**
   - refused + dodged = 0
   - claimed actions = 0
   - tool args ≥ 92%, no-call 100%
   - no quality regression
   - cached voice first token ≤ ~150 ms
4. **If the adapter fails:** keep the base model and log it.

## Decisions for Rohit

1. **Go:** session 1 as above. Secure Cloud is recommended; the cost check estimates $2.83 against the $9 stop line.
2. **Starting the pod:** from the console (send me the SSH address), or by me with the API (the key needs `pods:write`).

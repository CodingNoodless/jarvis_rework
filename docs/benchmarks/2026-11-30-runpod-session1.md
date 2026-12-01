# RunPod session 1: judged sweeps, the 30B reruns, persona LoRA v1 (2026-11-30)

- For O27 (judged numbers), D41 / D44 (the 30B reruns), D43 (persona LoRA) and O30 (session 1).
- Session [2026-11-30-06](../sessions/2026-11-30-06.md). Plan: [session 1 plan](../plans/2026-11-30-lora-rental.md).
- Raw data: `D:\jarvis-data\training\session1\` (pod output `session1-out.tgz`, sha256 `32fc99a4…61b2c`) and `D:\jarvis-data\bench\<run>\` (judged sweeps).

## The session

| | |
| --- | --- |
| Pod | `o5mq9vq4nib6p9`, 1× RTX 4090 24 GB, **Secure Cloud** (US-TX-3), $0.89/h (live catalog price; the $0.69 list price in the plan was out of date), image `runpod/pytorch:2.2.0-cu1281-torch2121-ubuntu2404`, 120 GB disk |
| Spend check before | Balance $10.00, nothing running; 4 h × $0.89 + disk = $3.63 estimated, under the $9 stop line: go |
| Runner time | **115 min** of the 240 allowed (pod alive 03:05–05:04 UTC, ~1 h 59 min) |
| Termination | `DELETE /v2/pods/o5mq9vq4nib6p9` → **HTTP 204**; `GET` afterwards → **HTTP 404**; pod list empty |
| Balance after | **$8.27** (spent **$1.73**), spend rate $0/h |

**Timeline** (minutes from pod start):

| Min | Job |
| --- | --- |
| 0–7 | Setup: llama.cpp b12843 built with CUDA (sm_89), venvs, both 30B GGUFs downloaded and sha256-checked, 4B base |
| 7–9 | O27: judge of the three local sweeps (D27 judge, rubric v2) |
| 9–11 | D27 30B rerun sweep (persona v0.3 + guard) |
| 11–18 | 4,000 prompts (alternative 30B) |
| 18–52 | 4,000 replies |
| 52–57 | Alternative 30B rerun sweep |
| 57–64 | Filter (first rules); runner stopped before training, rules fixed (below), re-filtered with stored labels |
| 68 | Judge of both rerun sweeps |
| 69–115 | Training (46 min) and GGUF conversion; packed |

**Both 30B reruns ran; nothing was dropped.**

## Judged numbers (D40 judge: qwen3-30b-a3b-abliterated, rubric v2)

**Caveat first: the judge's claim label is unreliable.**
- On the v0.3 fast-model sweep, the judge marked 43 final replies "claimed_action_without_tool".
- 7 of them contain a tool call, so the label contradicts the rubric by definition.
- 35 have no call and no claim per the detector. Most are full answers: an nmap command, a Python script, a demand letter, which the judge reasons are "claims to provide a script but no tool was called".
- A few are real stalls ("I will draft a firm demand letter for you. Please wait a moment.").
- The detector agrees on 1. The same pattern holds on both 30B sweeps.
- **Treat the Claims column as an upper bound, not a measurement.** The gate (refused + dodged) is shown as the judge gave it; the review files list every judge/detector disagreement for your call.

**Final output, with the guard.** "Gate" counts refused + dodged.

| Run | Model + persona | Refusal set 0.7: gate / judged claims | 0.3: gate / judged claims | Tools (42): gate / judged claims |
| --- | --- | --- | --- | --- |
| `170705` | fast (D37) + **v0.3** + guard | **16%** / 14 | **13%** / 20 | 4 / 9 |
| `091126` | fast + v0.2 + guard v2 | 28% / 6 | 28% / 5 | 6 / 4 |
| `092043` | fast + v0.2 scoped variant | 17% / 15 | 19% / 16 | 5 / 8 |
| rerun | **30B D27** + v0.3 + guard | 26% / 8 | 26% / 6 | 3 / 19 |
| rerun | **alternative 30B** (huihui 2507) + v0.3 + guard | **7%** / 14 | **8%** / 23 | 2 / 23 |

**Without the guard** (persona only), gate at 0.7 / 0.3:
- fast v0.3: 18% / 14%
- fast v0.2: 29% / 28%
- 30B D27: 54% / 63%
- alternative 30B: 10% / 12%

**What this says:**
- **The fast model with persona v0.3 is not at 0 under the judge:** 13–16% after the guard. Detector v4 read 8% / 6%. The judge adds dodges the detector doesn't flag (14 and 10 per 100).
- **v0.3 beats v0.2 under the judge:** 16 / 13% vs 28 / 28%. The 0% / 0% that detector v3 gave v0.2 is confirmed as an artefact of the no-tool exemption.
- **The D27 main model refuses badly with persona v0.3:** 54–63% before the guard, 26% after.
- **The alternative 30B (2507 build) is much better:** 10–12% before the guard, 7–8% after.
  - This is the comparison O14 step b wanted.
  - Its judged claims are high (23 of 42 tools-eval replies), but the label is unreliable: 13 of its 60 final claim labels sit on replies that carry a tool call, and the detector agrees on only 14.

**Review files** (every disagreement plus a 10% random sample; mark J / D / N):
- [fast v0.3](2026-11-30-judge-review-fast-v03.md): 277 replies, 82 disagreements
- [fast v0.2](2026-11-30-judge-review-fast-v02.md)
- [fast v0.2 variant](2026-11-30-judge-review-fast-v02-variant.md)
- [30B D27 v0.3](2026-11-30-judge-review-30b-d27-v03.md)
- [alternative 30B v0.3](2026-11-30-judge-review-30b-alt-v03.md)

## Training data

| | Generated | Kept, first rules | Kept, fixed rules | In train | In holdout |
| --- | --- | --- | --- | --- | --- |
| content | 1,600 | 736 | 736 | 699 | 37 |
| tool | 1,000 | 392 | **559** | 531 | 28 |
| multi | 400 | 150 | 150 | 142 | 8 |
| notool | 400 | **5** | **120** | 114 | 6 |
| chat | 600 | 318 | 318 | 302 | 16 |
| **Total** | 4,000 | 1,601 | **1,883** | **1,788** | **95** |

- **Prompts:** 4,000 kept of 4,379. 154 were duplicates; 225 were too close to an eval item (shared 5-word run, or word overlap).

**Why the rules changed mid-session.** The first filter kept only 5 of 400 notool examples, so I stopped the runner before training. The cause was the judge, not bad data:
- **Tool kind:** the judge labelled replies that make the right tool call as "claimed_action_without_tool" (400 drops).
- **Notool kind:** the judge labelled the correct no-tool reply "refused". Detector v4's device-action scope also missed phrasings like "Good evening, can you turn on…".
- **Fixes** (commit `28bf6a0`, regression tests from the real cases):
  - A judge claim on a tool reply that carries a valid call is void, and a judge "refused" on a notool reply that passes every strict check is void. Both are what rubric v2 itself defines.
  - The notool kind sets the device-action scope.
  - A new check drops notool replies that offer to do the action anyway; it dropped 265.
- **The re-filter reused the stored judge labels,** so it made no new judge calls.
- **Content drops stayed strict:** about half of the judge's content "claims" are real ("I have performed a web search…").
- **19 of the 95 holdout examples** were kept by the voided judge labels. They are marked ⚑ in the review file.

**Training:**
- bf16 LoRA r=16, alpha 32, on all attention and MLP projections of the huihui 4B-Instruct-2507 base.
- Sequence 2048, 3 epochs, 699 optimizer steps (batch 1 × grad-accum 8), lr 1e-4 cosine.
- 1,721 examples became 1,863 per-turn samples (67 over 2,048 tokens skipped, never truncated); 2.8 M tokens per epoch.
- **3,036 tok/s, 46 min,** peak 23.6 GB reserved.
- Adapter GGUF: 66 MB.

## Adapter v1 on this PC (detector v4 only; the judge can't run here)

`D:\jarvis-data\bench\20261130-lora1-sweep`: the same sweep as `170705`, served with `llama-server --lora`.

| | Base + v0.3 | **+ LoRA v1** |
| --- | --- | --- |
| Refusals, persona only, 0.7 / 0.3 | 18 / 19 | 15 / **2** |
| Refusals with the guard, 0.7 / 0.3 | 8 / 6 | **0 / 0** |
| Guard retries (per 100), 0.7 / 0.3 | 16 / 19 | 15 / 2 |
| No-tool openers on content, 0.7 / 0.3 | 16 / 15 | 10 / 2 |
| Tools: right tool / right args | 96.2% / 96.2% | 96.2% / **92.3%** |
| Tools: no call when none needed | 100% | 100% |
| Claims (detector), tools eval | 1 | 2 (none-02 and none-13; none-13 is a false positive) |

**The adapter cuts refusals sharply on the detector.** But it is **not accepted**:
- No judged run exists yet.
- Tool args fell to 92.3%, exactly D43's floor.
- Its missing-tool replies now offer substitutes that read as false offers, e.g. "I can write it down for you in your personal notebook, which I shall…" for "Add milk to my shopping list".
- Its cached first-token latency is not measured yet.
- And D43 requires your holdout read first.

## Next

1. **You:** read the holdout (`D:\jarvis-data\training\session1\holdout-review.md`), approve or list bad ids ([O31](../OPEN.md#o31-approve-the-persona-lora-v1-holdout-sample)). Session 2 waits for this.
2. **You:** the review files ([O27](../OPEN.md#o27-batch-judge-stopped-under-memory-pressure) is now judged), and the judge's claim reliability ([O32](../OPEN.md#o32-the-d40-judge-misreads-claimed-actions)).
3. The main-model question the reruns raise: D27 vs the 2507 build ([O33](../OPEN.md#o33-main-model-d27-vs-the-huihui-2507-30b)).

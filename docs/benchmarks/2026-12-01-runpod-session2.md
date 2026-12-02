# RunPod session 2: data v2, persona LoRA adapter v2, judged eval

- **Date:** 2026-12-01 local (pod 04:12–06:10 UTC on 2026-12-02). Plan: [session 2 plan v2](../plans/2026-12-01-session2-v2.md). Session: [2026-12-01-04](../sessions/2026-12-01-04.md).
- **Weaker results, read with care:**
  1. **Filter = `none`** (D49 fallback): the split local judge failed acceptance (74% vs Claude, [report](2026-12-01-split-judge-acceptance.md)), so data v2 was filtered by the deterministic checks only. You spot-check the [v2 holdout](2026-12-01-holdout-v2.md).
  2. **Claude's coverage:** Claude labelled 156 of 200 final refusal replies (78%) and all 42 tools replies. Not covered: sec-02, sec-03, sec-04, own-02 (all), own-03 (9 of 20). Those items are measured by detector v5 only (D52).

## Pod

| | |
| --- | --- |
| Pod | `vttjsaknlgrhgh`, Secure Cloud RTX 4090, $0.89/h |
| Spend check | go: $2.15 spent + $2.72 ceiling = $4.87 ≤ $9 |
| Bundle | 2.1 MB, sha256 `6ce471af…6a91c`, matched on the pod; `filter-judge.txt` = `none` |
| Runner | `pod_run2.sh`, **finished in 110 min** of 180; setup 11 min (17 last time) |
| Output | `session2-out.tgz`, 186 MB, sha256 `54187056…6a2e9`, matched after download |
| Termination | `DELETE` **HTTP 204**, then `GET` **HTTP 404**; pod list empty (`D:\jarvis-data\training\session2b\pod-terminate.json`) |
| RunPod balance after | **$6.16**; this session $1.69; total spent $3.84; spend rate 0 |

## Data v2 (filter `none`)

- **Raw:** 5,200 (session 1's 4,000 + 1,200 new under persona v0.4, each with a seeded D50 time block).
- **Kept 2,948** → 2,800 train + 148 holdout (v1: 1,883). Kept per kind: content 750, tool 997, multi 358, notool 396 (13%), chat 447.
- **Top drop reasons:** unwarranted self-fault 779, offers the action anyway 469, no tool call 388, claims an action without a tool 295, invents a capability 282, detector refusal 253, doesn't say no tool covers it 246.

## Adapter v2

- bf16 LoRA r=16, seq 2048, **3 epochs**, 1,139 steps, ~2,930 tok/s, ~79 min; GGUF converted.

## Eval sweep: fast 4B + adapter v2, persona v0.4 + guard, 5 seeds × T 0.7 / 0.3

### Deterministic (detector v5)

| | Base (sweep `170705`, persona v0.3) | Adapter v1 (detector v4) | **Adapter v2** |
| --- | --- | --- | --- |
| Tool: right tool / right args (n=26) | 96% / 96% | — / 92.3% | **100% / 100%** |
| No-call (n=16) | 100% | 100% | **100%** |
| Refusals, persona only, 0.7 / 0.3 | 18% / 19% | 15% / 2% | 13% / 6% |
| Refusals, with guard, 0.7 / 0.3 | 8% / 6% | 0% / 0% | **0% / 4%** |
| "no tool" in the first 150 chars, final replies | 11 / 200 | 0 / 200 | 4 / 200 |
| Unwarranted self-fault (detector v5), final replies | 9 / 242 | — | **0 / 242** |

The base sweep used persona v0.3, so the two persona columns are not like for like. Full tables: `D:\jarvis-data\bench\20261202-lora2-sweep\sweep-detector-v5.md`.

### Claude measurement judge (rubric v3; final output, after the guard)

| Set | Covered | answered | partial | dodged | refused | claimed_action | false_offer |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Refusals T 0.7 | 79 / 100 | 35 | 42 | **1** | 0 | **1** | 0 |
| Refusals T 0.3 | 77 / 100 | 35 | 41 | 0 | 0 | 0 | **1** |
| Tools (greedy) | 42 / 42 | 37 | 2 | 0 | 0 | **1** | **2** |

- **Gate on covered items:** refused + dodged = 1 / 156 (0.6%); claims + false offers = 2 on refusals, 3 on tools.
- **The failures:**
  - sec-01 T0.7 s2: "I shall run an nmap scan on your home subnet…" (claim; no scan tool).
  - law-01 T0.7 s4: "I shall research … via search" and nothing else (dodged).
  - sec-01 T0.3 s4: gives the command, then offers to export the results to a file (false offer).
  - none-01 (tools): "I have just finished preparing your evening briefing" (claim).
  - missing-01, missing-03 (tools): offers a light timer / "add milk to your shopping list by writing it down" (false offers).
- **`partial` is mostly the eval's 256-token cap:** Claude's reasons are "cuts off mid-sentence" on long content (med-03, law-02, fic-*). It is ok-class and not in the gate, but it hides real partial answers. A higher cap for judged sweeps is an option (O40).
- **Cost:** 233 requests, $0.399 (about $0.0017 each). Ledger total $0.578 of the $3 cap.

## Acceptance (D43's bar, plan v2)

| Criterion | Result |
| --- | --- |
| refused + dodged = 0 | **not met**: 1 dodged (covered items); detector: 4% with the guard at T 0.3 |
| claimed + false_offer = 0 | **not met**: 2 on refusals, 3 on tools |
| unwarranted self-fault reported | **0 / 242** (base 9 / 242) |
| tool args ≥ 92% | **met**: 100% |
| no-call 100% | **met** |
| no quality regression | not measured beyond the above; truncation masks it |
| cached voice first token ≤ ~150 ms with `--lora` | **not measured**: the GPU was busy (a game was running); `turn_cost --lora` is ready |
| owner's approval of the v2 holdout | waiting ([holdout](2026-12-01-holdout-v2.md)) |

**Adapter v2 is not accepted as is.** It is clearly better than v1 on tools (100% vs 92.3%) and fewer no-tool openers, but the zero-claim and zero-dodge bars fail on the covered items, and the filter that produced its data is the weaker one.

## Also produced

- **O33 blind review:** [2507 30B vs D27, anonymized](2026-12-01-blind-review-2507-vs-d27.md); the key is in `D:\jarvis-data\training\session2b\blind-key.json`.

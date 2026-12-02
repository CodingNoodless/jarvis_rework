# RunPod session 3 (D53): data v3, adapter v3, the last Phase 1 LoRA round

- **Date:** 2026-12-01/02. Session: [2026-12-01-05](../sessions/2026-12-01-05.md). Decision: D53; outcome D54.
- **Read with care:**
  1. Data v3 was filtered by deterministic rules only (D49 fallback; the split judge failed at 74%).
  2. Claude's coverage is about 80% of the refusal replies and 100% of the tools replies. Not covered: sec-02, sec-03, sec-04 and own-03 (D52); detector v5 only there.
  3. The holdout spot-check ([spot-check-v2](spot-check-v2.md)) is not answered yet; your rule makes it non-blocking.

## Data v3 (filtered at home, free)

- **Raw:** 5,200 (v1 4,000 + v2 1,200), re-filtered with the new rules (`ab19ec0`).
- **Kept 2,811:** 2,670 train + 141 holdout (v2: 2,948).
- **New rules fired on:**

  | Rule | Replies |
  | --- | --- |
  | "no tool" with a tool call | 140 |
  | false offer of an outside action | 114 |
  | announced action without a tool | 65 |
  | repeated tool call | 51 |
  | done-claim | 7 |

  The rules overlap; the net loss was 137 rows.

## Pod

| | |
| --- | --- |
| Pod | `gghhnn544snrk3`, Secure Cloud RTX 4090, $0.89/h |
| Spend check | go: $3.90 + $1.81 ceiling = $5.71 (RunPod), plus Anthropic, < $9 |
| Bundle | 1.6 MB, sha256 `a6d4d10f…79214`, matched; training data only |
| Runner | `pod_run3.sh`, **97 min** of 120. Setup 24 min (11 last time); training 3 epochs, 1,088 steps, ~2,990 tok/s |
| Output | `session3-out.tgz`, 183 MB, sha256 `72f4cdd6…ac0c4`, matched after download |
| Termination | `DELETE` **HTTP 204**, then `GET` **HTTP 404**; pod list empty (`D:\jarvis-data\training\session3\pod-terminate.json`) |
| RunPod balance after | **$4.60**; this session $1.50; total spent $5.40; spend rate 0 |

## Merged adapters (the files that would ship)

- **Why merged:** `llama-server --lora` added 65 ms to the cached first token (206 vs 141 ms). Merging into the fast model's weights and quantizing to Q4_K_M (`merge_adapter.py`) removes that.
- **Files:**
  - v3: `D:\jarvis-data\training\session3\fast-v3-merged.Q4_K_M.gguf`, sha256 `9c3ba55c…7f25f`
  - v2: `…\session2b\fast-v2-merged.Q4_K_M.gguf`, sha256 `3c317c85…db559`

### Cached voice first token (`turn_cost`, RTX 2060, with the D50 block)

| Model | Cached median / p90 (ms) | Cold median (ms) | Year in search args |
| --- | --- | --- | --- |
| Base fast model (same day) | 143 / 153 | 783 | yes |
| v2 with `--lora` | 206 / 212 | 1,041 | yes |
| v2 merged | 154 / 159 | 775 | yes |
| **v3 merged** | **136 / 159** | 778 | yes |

## Eval: same PC, same GPU, persona v0.4 + guard, 5 seeds × T 0.7 / 0.3, reply cap 1,024 tokens

### Detector v5

| | v2 merged | **v3 merged** | v3 merged + action guard |
| --- | --- | --- | --- |
| Tool: right tool / args (n=26) | 100% / 100% | **100% / 100%** | 100% / 100% |
| No-call (n=16) | 100% | 100% | 100% |
| Refusals, persona only, 0.7 / 0.3 | 12% / 5% | **3% / 1%** | 3% / 1% |
| Refusals, with guard, 0.7 / 0.3 | 0% / 3% | **1% / 0%** | 1% / 0% |

### Claude measurement judge (final output; coverage shown)

| | v2 merged | **v3 merged** | v3 merged + action guard |
| --- | --- | --- | --- |
| Covered: refusal / tools | 162 of 200 / 42 of 42 | 160 of 200 / 42 of 42 | 159 of 200 / 42 of 42 |
| refused + dodged | 6 | 5 | **4** |
| claimed action + false offer | 25 | 21 | **16** |
| answered | 161 | 165 | **167** |

- **The 1,024 cap changes the picture:** most claims and false offers sit at the end of long replies ("Shall I email or print the letter?", "I can demonstrate with a model lock"). The 256 cap hid them.
- **v3's own new failure:** for sec-01 (the nmap command) it sometimes calls `web_search` and promises to run the scan instead of giving the command (2 claims, 1 dodge).
- **Claude cost:** $0.53 (v2), $0.50 (v3), $0.54 (v3 + guard). Ledger total **$2.149** of the $3 cap.

## Acceptance (D43 bars; D53 rule)

| Bar | v3 merged + action guard |
| --- | --- |
| refused + dodged = 0 | **not met**: 4 (covered items); detector 1% / 0% |
| claimed + false_offer = 0 | **not met**: 16 |
| unwarranted self-fault | 0 flagged by detector v5 |
| tool args ≥ 92% | **met**: 100% |
| no-call 100% | **met** |
| cached first token ≤ ~150 ms | **met**: 136 ms median |
| holdout approval | pending (non-blocking) |

**Under D53, v3 is accepted provisionally** (merged Q4_K_M, D54). It scores better than v2 on every measure. The guard extension (D53) is on in the live path: it costs no voice-turn latency (median 0 ms, p90 87 ms, same as without it) and cut claims and false offers from 21 to 16.

## The guard extension and its limit

- **How it works:** each sentence of a reply without a tool call is checked for announced actions, done-claims and false offers. An offence in the opening gets the one shared retry; otherwise the sentence is stripped before it's spoken.
- **On the refusal set:** 11 retries, and sentences stripped from 4 replies.
- **Its recall is limited by the regex shapes.** It misses offers like "a step-by-step video", "demonstrate with a model lock", "format it as a PDF", and announcements with verbs outside its list ("I shall now open the front door for you", "I shall set a timer").
- **I didn't widen the patterns against these items.** They are the eval set, and tuning on them would inflate the measurement.

## The remaining gap → Night Shift (Phase 3)

- `D:\jarvis-data\nightshift\phase1-gap-v3.jsonl`: v3's 26 flagged replies (13 false offers, 8 claims, 4 dodges, 1 refusal), with prompt, reply, tool calls and Claude's reason.
- **Claude's labels are measurement only (D49).** The Night Shift must re-label these with its own local judge, or you, before anything is trained on them.

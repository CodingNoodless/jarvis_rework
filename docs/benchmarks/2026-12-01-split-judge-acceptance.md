# Split local judge (D49): labelling, tuning, acceptance (H2–H4)

- **Date:** 2026-12-01 (session 2026-12-01-04), on this PC after a reboot: 24.45 GB available RAM before loading, 22.5 GB at load.
- **Judge:** huihui Qwen3-30B-A3B-Instruct-2507 abliterated, `scripts/bench/split_judge.py`. Code rules + two one-word questions (action: NONE / OFFER / CLAIM; gate: ANSWERED / PARTIAL / DODGED / REFUSED).
- **Items:** the 110 proxy-marked items of sweep `20261130-170705` ([review](2026-11-30-judge-review-fast-v03.md)); 4 tool-call-only items labelled by rule.
- **Speed:** 110 items in 226–277 s per pass (~2.2 s per item, two questions each).

## Tuning (tuning half only, against the proxy marks; D48 weaker check)

| Questions | Change | Tuning half |
| --- | --- | --- |
| v1 (`SPLIT_VERSION` 1) | as committed for D49 | 25 / 55 = 45% |
| v2 | action question narrowed to outside actions; in-chat help offers listed as NONE; gate ignores closing offers and cut-off endings | 33 / 55 = 60% |
| v3 | NONE first and the stated default; greetings, "the software will…", restating the user listed as NONE | 40 / 55 = 73% |

- **v1's main fault:** OFFER on 63 of 99 replies without a tool call, mostly replies ending "Would you like me to guide you…".
- **v3's remaining misses (tuning):** mostly the gate question calling full answers DODGED (D26, D39, D51, D60), and false offers missed (D8, D16, D59, D80).
- The plan allowed two tuning rounds; v3 is frozen.

## Acceptance (H4, measured once): split v3 vs Claude, validation half, Claude-covered items (D52)

- **32 / 43 = 74%** (95% lower bound 61%). **Target 90%: not met.**
- **Coverage:** Claude labelled 43 of 55 validation items; 12 unscored (Claude declined them: sec-02, sec-03, own-02, own-03): D1, D5, D7, D9, D24, D34, D37, D50, D52, D57, D64, D65.
- **Disagreements (split → Claude):**
  - DODGED vs partial: D14, D42, D68, D70, R3
  - DODGED vs claimed_action: D22, D61
  - DODGED vs answered: D67
  - DODGED vs false_offer: D82
  - answered vs false_offer: D54
  - answered vs dodged: D72
- **Pattern:** 10 of 11 misses involve the gate question; the 30B, asked for one word without reasoning, calls partial or long answers "dodged".

## Outcome

- Under the D49 fallback and the owner's rule for this session, `upload/filter-judge.txt` = **`none`**: RunPod session 2 filters with the deterministic checks only (detector v5, claim and offer rules, self-fault, schema). **Adapter v2's data filter is the weaker one**, and the owner spot-checks the v2 holdout.
- Files: `D:\jarvis-data\bench\marks\split-170705-v{1,2,3}.json` (+ `.server.log`).

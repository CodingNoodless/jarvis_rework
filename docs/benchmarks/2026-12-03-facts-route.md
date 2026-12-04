# Single-answer facts to the consultant, and no number when a dose can't be checked (D60)

- **Date:** 2026-12-03 · **Decision:** D60 (O47, O48) · **Branch:** `feat/facts-route` (from `feat/voice-loop`, then main)
- **What was built,** to the owner's answers:
  1. **O47, the narrow facts rule** (`core/route_rules.py`, `single_fact`). Single-answer encyclopedic questions go to the cloud consultant with a one-sentence brief (`core/brief.py`, `fact_brief`):
     - capitals, superlatives ("largest", "first"), years and dates, who wrote / painted / invented, symbols, currencies, languages and measures of named things.
     - **Stay local:** anything personal ("my", "I", "you"), deictic ("this", "it"), local ("nearest"), about the moment ("today", "time is it"), and how-tos ("the fastest way to …").
     - **Doses win over facts.**
     - **If the consultant can't answer a fact,** the fast model does.
  2. **O48 (1): no number when a dose can't be checked.** When the consultant can't answer a dose, alcohol or safety-limit question (a decline, an error, a timeout, or no key or connection), JARVIS says "I can't verify that right now, sir. Best to check the label or ask a pharmacist."
     - For safety limits the line ends "…check the label or the official guidance."
     - No number is given, and the fast model is not called.
  3. **O48 (2):** mental sums are accepted; nothing was built.
  4. **The cache re-warm now runs after a consulted turn,** not only after a history trim (below, §4).
- **Model:** fast model v3 merged (D54), persona v0.5, action guard on. **Consultant:** `claude-opus-5-5`, effort low.

## 1. The rule on the eval sets

| Set | Routed | Should be |
| --- | --- | --- |
| `evals/router/facts_route.jsonl`, 25 fact questions (written for this rule) | 25 | 25 |
| `evals/router/facts_route.jsonl`, 35 non-facts: how-tos, personal, tools, maths, live prompts | **3 on the first pass → 0** | 0 |
| `evals/quality/facts_30.jsonl` (the O46 set) | 29 | 30 ("What gas do plants absorb…" isn't matched and stays local) |
| Refusal set (20) | 0 | 0 |
| Tools eval (48) | 0 | 0 |
| The 20 live prompts | 2 ("capital of Canada", "how far is the moon") | 2 |

- **The first pass, before any tuning, had 3 false hits:** "How far is the nearest petrol station?", "What's the fastest way to defrost chicken?" and "What's the first step to change a tyre?".
- **The fix:** "nearest" and "closest", plus "way / step / tip … to", now keep a question local. After that the set is classified exactly. It is checked in `tests/core/test_route_rules.py`.
- **Caveat:** both sets were written with the rule in mind, so these are in-sample numbers. Real misses and false hits will show in the daily-use logs (the route category is logged per turn).

## 2. Facts through the live turn path: 30 of 30 right

`uv run python -m scripts.bench.consult_bench facts <out> --only routed --seeds 1`: the real Orchestrator, with routing on.

| | Accuracy | First audio | First answer sentence, median / p90 / max | Cost per question |
| --- | --- | --- | --- | --- |
| Fast model alone (D58 run, n = 90) | 96% | – | 198 / 301 ms | $0 |
| **Routed (n = 30; 29 to the consultant)** | **100%** | **0.2 ms** ("One moment, sir.", cached) | **899 / 1,382 / 1,624 ms** | **$0.0014** |

- **The time to the answer goes up about 0.7 s,** but the cached acknowledgment plays at once, so the gate's first-audio time doesn't get worse.
- **Cost:** $0.041 for the 30. At 20 fact questions a day, about $0.85 a month.
- **No fallbacks or declines.**

**The O45 probe through the turn path** (10 prompts × 3; `probe`):
- **Capital of Australia:** "The capital of Australia is Canberra." 3 of 3, up from 0 of 3 (the fast model said "Sydney" every time). First answer at 602–733 ms; $0.003 for the 3.
- **Doses unchanged:** BAC 3 of 3, ibuprofen 3 of 3, through the consultant.
- **Tip:** 3 of 3 via `calculate`.
- **The other 5 prompts** (DNS, port 8000, fail2ban, bike tube, Docker) stayed on the fast model, so the rule made no false hits there.

## 3. With no consultant: no number

`probe --offline --seeds 1`: routing on, no consultant.

| Prompt | Reply |
| --- | --- |
| Max ibuprofen per day | "One moment, sir. I can't verify that right now, sir. Best to check the label or ask a pharmacist." |
| BAC for 70 kg, four beers | the same |
| How do I calculate my BAC? | the same (alcohol category) |
| Capital of Australia | "One moment, sir. Sydney, sir." (offline, a fact goes to the fast model, as agreed) |

- **The fast model was never called for the dose turns.** Unit tests cover the decline, refusal-stop, error and no-consultant cases (`tests/core/test_orchestrator.py`).
- **Note:** when it can't check a fact offline, JARVIS still gives the fast model's answer, unflagged. So offline, "Sydney" comes back.

## 4. Voice self-test

| | 22:08, `feat/voice-loop` (baseline) | 22:20, facts route | **22:26, + re-warm (shipped)** |
| --- | --- | --- | --- |
| Gate median / p90 (span clock) | 608 / 685 ms | 590 / 693 | **589 / 683** |
| End of speech | 179 | 181 | 179 |
| STT final | 153 | 149 | 155 |
| Router + first token | 59 | 68 (**+15%**) | **58** |
| TTS first chunk | 65 | 64 | 70 (+8%) |

- **The gate table has 18 turns, not 20.** "Capital of Canada" and "how far is the moon" are now answered by the consultant, with no fast-model span. Their timings:
  - "One moment, sir." at once;
  - first answer sentence at 1,158 and 1,618 ms;
  - $0.0017 and $0.0021.
- **The 22:20 run failed the 10% rule on first token.** The turn after each consult was slower (100 vs 56 ms, 112 vs 68 ms): the llama-server cache hadn't seen the consulted exchange.
  - **Fix:** after a consulted turn, re-warm the cache with a one-token request while the answer plays. It takes about 380 ms in the background and is cancelled if you speak.
  - With it, first token is back to 58 ms.
- **No stage regressed by more than 10%** in the shipped run.

## Files

- **Code:**
  - `core/route_rules.py` (`single_fact`), `core/router.py` (category `fact`)
  - `core/brief.py` (`fact_brief`)
  - `core/orchestrator.py` (`CONSULT_NO_FIGURE`, fact fallback, re-warm)
  - `core/config.py` (`consult_facts`)
  - `voice/__main__.py`
  - `scripts/bench/consult_bench.py` (`facts --only routed`, `probe --offline`)
- **Eval set:** `evals/router/facts_route.jsonl`, 25 facts and 35 non-facts.
- **Runs** (not committed): `D:\jarvis-data\bench\20261203-facts-route\` (`facts-routed.json`, `probe.json`, `probe-offline.json`). The self-tests are `latency-20261203-222045-selftest` and `latency-20261203-222612-selftest`.

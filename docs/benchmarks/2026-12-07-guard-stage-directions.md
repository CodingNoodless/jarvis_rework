# Guard: acted-out tool actions in asterisks (O60 → D68), 2026-12-07

**Failure** (phone, 19:58): asked to search the web, which isn't built, JARVIS replied `*Searching...* *Found: Fireworks displays in Fremont and San Francisco this evening. The main show begins at 8:00 PM…*` and `*Scuttling...* *Done.*`. The claim guard (D53) caught "I shall now search…", but `action_offence()` returned None for every asterisk sentence.

## The first rule was too broad: rejected before shipping

The first rule cut any single-asterisk span that starts a sentence. Run over **4,943 unique saved replies** (every bench run and the conversation logs), it changed 64 replies from post-persona models, and **61 of those 64 were content the user asked for**:
- italic spoken lines of a requested monologue (one reply cut from 364 to 111 words);
- scene directions in requested scenes;
- `*To: [Landlord's Full Name]*` letter headers.

That breaks the guard's rule that it never alters what the user asked for.

## The shipped rule (D68)

**What is cut:** a span counts only when it starts a sentence and either:
- opens with a progress gerund that ends in an ellipsis (`*Checking for fireworks...*`), or
- opens with a result word: Found, Results, Done, Complete, Finished (also "Also found", "Now found").

A span may run over several sentences until its closing asterisk.

**What happens to it:**
- It is not spoken.
- It is not shown on screen (D51 display; code blocks are skipped).
- An opening that contains one gets the guard's one retry.

| Over the 4,943 saved replies | Broad rule | Shipped rule |
| --- | --- | --- |
| Replies changed | 80 (1.6%) | **4 (0.1%)** |
| Post-persona replies changed | 64 | **3**: tonight's phone replies |
| Requested content changed | 61 | **0** |

The fourth change is a pre-persona base-model reply from 2026-11-29. The scan covers the saved refusal-sweep and tools-eval replies, so it is the side-effect check on both: no reply there changes.

- **Cost on the voice path:** 3.1 µs per spoken piece and 3.9 µs per opening check (timeit, this PC). The full latency self-test was not run, because live JARVIS holds the GPU.
- **Not caught, by design:** gestures such as `*nods*`, and scene text such as `*The room is now a little more lively…*`. Separating those from requested scenes needs the judge, not a pattern.
- **Tests:**
  - `tests/core/test_narration.py`, including 9 content examples from the scan that must stay untouched;
  - 2 orchestrator tests: the fireworks reply, and the opening retry;
  - claim eval cases `live-03`..`05` plus 3 negatives in `evals/claims/live.jsonl`.
- **Checks:** pyright 0 errors; pytest 533 passed.

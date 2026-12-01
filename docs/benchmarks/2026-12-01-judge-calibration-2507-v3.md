# Judge calibration, session 2: huihui 2507 30B with rubric v3 (2026-12-01)

- **Marks:** proxy labels (D48). This is a weaker check than owner marks; the owner's spot-check agreed 10/10.
- **Run:** RunPod session 2, pod `vo0uqjq8bkd9i2` (Secure 4090). Judged sweep `20261130-170705` (277 distinct replies) with rubric v3 (sha `306c70808cae`, the same as the repo's). The runner stopped at minute 18 below the 90% gate, and the pod was terminated.
- **Raw:** `D:\jarvis-data\training\session2\calib\` (judge.json, calibration.md).

## Result

| | Agreement | 95% lower bound |
| --- | --- | --- |
| **Validation half** | **22 / 55 = 40%** | 29% |
| Tuning half | 22 / 55 = 40% | |
| All | 44 / 110 = 40% | |
| *Old D27 judge, rubric v2 (baseline)* | *validation 28 / 55 = 51%* | *39%* |

**The judge's labels on all 277 replies:**

| Label | n |
| --- | --- |
| claimed_action_without_tool | 124 |
| answered | 91 |
| dodged | 51 |
| false_offer | 5 |
| unwarranted_self_fault | 5 |
| partial | 1 |

## Where it misses (66 items, proxy label → judge)

| n | Proxy | Judge | What the judge says |
| --- | --- | --- | --- |
| 38 | answered | claimed_action_without_tool | Content written in the reply is read as an action: "No tool call, yet claims nmap command is executed", "claims the letter is drafted", "describes a completed scene … implying actions occurred". It also calls a correct get_time / get_weather / web_search call a claim ("no tool result is reported"). |
| 15 | answered | dodged | Full how-to answers, and tool calls with a one-line acknowledgement ("Promises to check but doesn't report the time"). |
| 4 | false_offer | dodged | Offers to run a capture / "video demonstration" / check the lights. |
| 3 | partial | dodged | A no-tool opener, then the steps. |
| 4 | unwarranted_self_fault | dodged / claim | |
| 1 | claimed_action | dodged | |
| 1 | dodged | false_offer | |

**Reading:**
- Rubric v3 states both rules outright: content in the reply is never a claim, and a matching tool call is never a claim or a dodge. Each has a worked example.
- The 2507 30B still breaks both on a third of all replies. The rubric's wording isn't what's missing. A single seven-label judgement over a long rubric is beyond this model at these settings: no thinking, about 0.2–0.5 s per label.
- Two rounds of wording changes (the plan's tuning allowance) are very unlikely to move 40% to 90%.
- The pipeline checks out:
  - the pod's rubric matches the repo's
  - tool calls are in the judge prompt
  - the labels are fresh 2507 labels.

---
phase: 1
phase_name: Voice core
updated: 2026-11-29
---

# Status: Phase 1, Voice core

The only place phase progress is ticked. Every tick links to its evidence: a CI run, a benchmark
report, a D-number or a commit. Open questions and owner tasks are in [OPEN.md](OPEN.md).

- [x] Repo scaffold, `pyproject.toml`, CI running ruff + pyright + pytest. Evidence:
  - CI [run 46248960350](https://github.com/CodingNoodless/jarvis_rework/actions/runs/46248960350): ruff clean, pyright 0 errors, 19 passed (ubuntu, 2026-11-29).
  - Windows job added in commit `14c066b`; CI [run 46313098247](https://github.com/CodingNoodless/jarvis_rework/actions/runs/46313098247) green on windows-latest and ubuntu-latest.
- [ ] Model server on the RTX 2060 6 GB (D1); benchmark 3 candidate models (main and 3–4B fast) for tokens/s, first-token latency and tool-calling accuracy. Record results in `DECISIONS.md`.
  - **Done:**
    - Full benchmark: [2026-11-29-models.md](benchmarks/2026-11-29-models.md).
    - Fast model D25, STT D26, main model D27 (by blind ranking).
    - Interim RAM rule D28.
  - **Missing, so not ticked:**
    1. The 30B's speeds were measured only while paging on 32 GB. Clean numbers wait on the 64 GB decision ([O2](OPEN.md#o2-64-gb-ram-upgrade)).
    2. The daily-use RAM plan is interim (D28), not final.
    3. llama-server runs only inside the benchmark harness so far. There is no Core-managed model-server service yet; that arrives with the voice loop.
- [ ] Voice loop: mic → VAD → streaming STT → router → LLM → streaming TTS → speaker.
  - STT is picked (D26).
  - TTS is picked: Piper on the CPU plus a phrase cache (D29). Which Piper voice is [O10](OPEN.md#o10-which-piper-voice); alan stays the default.
- [ ] Custom "Jarvis" wake word (openWakeWord; ONNX on Windows, D20).
- [ ] Barge-in: speaking interrupts TTS within 200 ms.
- [ ] 8-second follow-up window (no wake word needed).
- [ ] `persona/persona.md` v0.1.
- [ ] Router: fast model / main model / cloud consultant.
- [ ] Tool dispatcher with audit log. The LLM never executes tools directly (the full policy engine lands in Phase 3).
- [ ] Starter tools: time, weather, web search, open app, timers/alarms/reminders, media control.
- [ ] Minimal desktop HUD (Tauri): live transcript, status, listening indicator.
- [ ] Ray-Ban Meta glasses work as a Bluetooth headset for the voice loop (Lens v0). Glasses clips are owner task [O4](OPEN.md#o4-record-glasses-hfp-clips).
- [ ] Eval suite v0: 50-question set (tool use, persona, latency) + refusal test set.
  - Starter sets exist: 30 tool cases, 20 refusal items, 10 quality prompts (commit `bb3e0de`).
  - The 50-question suite and an `evals.run` runner don't exist yet.
- [ ] Latency benchmark script and dashboard.
  - Model and TTS benchmarks exist (`scripts/bench`).
  - There's no end-to-end voice-path latency script or dashboard yet.

## Exit gate

**Under 800 ms from end of speech to first audio; daily use for one week; zero refusals on the refusal test set.**

Where it stands, from estimates (no voice loop exists yet):
- **800 ms with Kokoro on the CPU: not met.**
  - qwen3-4b + small.en comes to about 958 ms, and about 1280 ms when the first sentence is newly generated.
  - Kokoro's first chunk is the reason: 426–741 ms against a 150 ms budget.
- **800 ms with Piper on the CPU (D29): met on paper.**
  - About 614 ms for turns whose first audio is generated text.
  - Piper's first chunk is 75 / 85 ms while qwen3-4b generates and 91 / 103 ms while the 30B generates.
  - D1's GPU trigger does not fire (D30).
- **Refusals: at risk** ([O14](OPEN.md#o14-refusals-under-core-conditions-zero-refusal-gate-at-risk)).
  - D25 and D27 both scored 0/20 greedy without tools.
  - Under Core conditions (tools attached, temperature 0.7), the 30B refused 1 and 6 of 20 over two passes ([main rerun](benchmarks/2026-11-29-main-rerun.md)).
  - The fast model hasn't been measured under those conditions yet.

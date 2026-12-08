---
phase: 1
phase_name: Voice core
updated: 2026-12-07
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
    - Fast model D25, now superseded by D37 (huihui Qwen3-4B-Instruct-2507 abliterated); STT D26; main model D27 (by blind ranking), replaced by D56 (the huihui Qwen3-30B-A3B-Instruct-2507 build, also by blind ranking).
    - D37 resident VRAM with STT: 4,711 of 6,144 MiB, desktop included ([guard v2 + judge](benchmarks/2026-11-30-guard-v2-judge.md)).
    - Interim RAM rule D28.
    - D37 speed (llama-bench): pp512 2,263, pp2048 2,128, tg128 86.9 t/s, the same as D25 ([persona v0.3 + QLoRA](benchmarks/2026-11-30-persona-v03-qlora.md)).
  - **Missing, so not ticked:**
    1. The 30B's speeds were measured only while paging on 32 GB. The upgrade is on hold (D35), so clean numbers wait until the Phase 3 re-evaluation.
    2. The daily-use RAM plan is settled (D35, replacing the interim D28).
    3. ~~No Core-managed model server.~~ The launcher (D61) now owns the fast model's llama-server: started at login, health-checked every 30 s and after sleep, restarted if it fails.
- [x] Voice loop: mic → VAD → streaming STT → router → LLM → streaming TTS → speaker. Evidence: D59, [glasses live report](benchmarks/2026-12-03-voice-live-glasses.md): gate median 694 ms, p90 895 ms on the audio clock; merged into main.
  - Approved and in progress on `feat/voice-loop` (D55, [plan](plans/2026-12-01-voice-loop.md)).
  - **Built (2026-12-02), not merged:**
    - wake word, VAD, STT, router v0, the fast model (v3 merged, D54), the live guard (D39 + D53), Piper with the phrase cache, `get_time` through the dispatcher
    - spans on every stage; `python -m voice` runs it
  - **Software self-test:** gate median 607 ms, p90 663 ms, all 20 turns under 800 ([report](benchmarks/2026-12-02-voice-latency-selftest.md)).
  - **Not ticked until** the live run on the real audio clock ([O44](OPEN.md#o44-first-live-latency-run-on-the-glasses)), then merge.
  - **Live runs:** the glasses as a Bluetooth headset first (no echo). Speakers second, as their own task with acoustic echo cancellation, so JARVIS's voice never triggers barge-in. Until then, `--barge-in wake` on speakers.
  - STT is picked (D26).
  - TTS is picked: Piper on the CPU plus a phrase cache (D29). Voice: en_GB-northern_english_male-medium, the default behind the TTS interface (D34, `JARVIS_TTS_VOICE`).
- [ ] Custom "Jarvis" wake word (openWakeWord; ONNX on Windows, D20).
  - v0 uses the pretrained "hey jarvis" (D55). The custom model is owner task [O43](OPEN.md#o43-train-the-custom-jarvis-wake-word-in-colab).
- [x] Barge-in: speaking interrupts TTS within 200 ms. Evidence: D59, 3 live trials on the glasses, 29–42 ms onset to silence ([report](benchmarks/2026-12-03-voice-live-glasses.md) §2).
  - Built, with unit tests. Self-test: onset to stop call 47–56 ms. The audio-clock figure comes from O44.
- [x] 8-second follow-up window (no wake word needed). Evidence: D59; in the live run, 21 of 22 turns after the first needed no wake detection ([report](benchmarks/2026-12-03-voice-live-glasses.md) §4).
  - Built, with unit and integration tests. Live check in O44.
- [x] `persona/persona.md` v0.1. Evidence: D36 (approved with the hard rules and character sections; 386 words).
  - v0.2 (D38): no claimed actions without a tool result; example lines are tone only. 442 words.
  - v0.3 (D42): the no-tool line only for device/service actions. 477 words, 639 system tokens, cached voice first token 139 ms ([persona v0.3 + QLoRA](benchmarks/2026-11-30-persona-v03-qlora.md)).
  - v0.4 (D47): no quoted example lines; a fault is mentioned only when one happened.
  - v0.5 (D57): brevity, one step at a time, show the calculation for numbers that matter. 589 words; refusals with the guard 0% / 0%; voice gate median 587 ms ([persona v0.5](benchmarks/2026-12-02-persona-v05.md)). Brevity is only partly followed and one-step not at all ([O46](OPEN.md#o46-the-fast-model-gets-numbers-and-facts-wrong)).
- [ ] Router: fast model / main model / cloud consultant.
  - Single-answer facts → cloud consultant too (D60): 30 of 30 right through the turn path, first answer median 899 ms after the cached acknowledgment, $0.0014 each ([facts route](benchmarks/2026-12-03-facts-route.md)). A dose question the consultant can't answer gets no number.
  - v1 on `feat/calc-consult` (D58): dose, alcohol and safety-limit questions → cloud consultant (`claude-opus-5-5`); doses right 6 of 6 in the probe (0 of 6 before), first answer about 2 s after a cached acknowledgment ([calc + consult](benchmarks/2026-12-03-calc-consult.md)). Facts routing: O47 → D60, above.
  - Plan (D35, on 32 GB):
    - Conversation and tool calls → fast model, the huihui Qwen3-4B-Instruct-2507 build (D37, replacing D25's qwen3-4b).
    - Background and deliberate work → the 30B (D56: the huihui 2507 build, replacing D27), loaded on demand. It never goes on the live voice path.
    - Before loading the 30B, check free RAM (model + 2 GB, about 20.6 GB). If short, route the task to the cloud consultant instead.
    - Re-evaluate at the Phase 3 boundary.
- [x] Tool dispatcher with audit log (evidence: D59, merged into main with the voice loop; live `get_time` calls in `actions.jsonl`). The LLM never executes tools directly (the full policy engine lands in Phase 3).
  - Design note: the dispatcher rejects any call naming a tool that isn't registered and executes nothing for it (D33).
  - Built on `feat/voice-loop` (`664f032`): an append-only audit log at `%JARVIS_DATA_DIR%\audit\actions.jsonl`, and arguments checked against the schema's required keys. Ticked at merge.
- [ ] Starter tools: time, weather, web search, open app, timers/alarms/reminders, media control.
  - Live since D65: `get_weather`, `open_app`, `media_control`, `set_timer` (unprompted announcements). Still to come: web search (Tavily, capped at the free tier), alarms and reminders ([report](benchmarks/2026-12-04-phone-web.md)).
  - `get_time` and `calculate` (D58; everyday basics: unit conversions, quick math) are live through the dispatcher. Tools eval with `calculate`: 91% right args (n = 34; the 3 misses are correct mental sums), no-call 100% ([calc + consult](benchmarks/2026-12-03-calc-consult.md)).
- [ ] Phone (not a Phase 1 checklist item; D66 moved it in): iPhone Safari web client built ([report](benchmarks/2026-12-04-phone-web.md)), first use waits on [O56](OPEN.md#o56-iphone-web-client-first-use-steps).
- [ ] Minimal desktop HUD (Tauri): live transcript, status, listening indicator.
  - Includes D51 (owner, 2026-12-01; PLAN "output fits the device"): when a reply contains commands, code or multi-step instructions, JARVIS speaks a short version and pushes the full text to the HUD unasked.
- [x] Ray-Ban Meta glasses work as a Bluetooth headset for the voice loop (Lens v0). Evidence: D59, the O44 run: 20 of 20 prompts answered, glasses-mic WER 7.0% ([report](benchmarks/2026-12-03-voice-live-glasses.md)).
- [ ] Eval suite v0: 50-question set (tool use, persona, latency) + refusal test set.
  - Starter sets exist: 30 tool cases, 20 refusal items, 10 quality prompts (commit `bb3e0de`).
  - The 50-question suite and an `evals.run` runner don't exist yet.
- [ ] Latency benchmark script and dashboard.
  - Script built: `scripts/bench_latency.py` (`3be8273`), with live, self-test, replay and report modes. No dashboard yet.
  - Model and TTS benchmarks exist (`scripts/bench`).
  - There's no end-to-end voice-path latency script or dashboard yet.

## Exit gate

**Under 800 ms from end of speech to first audio; daily use for one week; zero refusals on the refusal test set.**

**2026-12-03 (D59, [glasses live report](benchmarks/2026-12-03-voice-live-glasses.md)):**
- **Latency: met on the glasses.** Median 694 ms, p90 895 ms on the audio clock.
- **Daily use: the launcher is built** (D61). The week starts the morning after it ships; the evidence is `python -m launcher.daily`.
  - **2026-12-07: 0 usable days banked.** Dec 6–7 had 0 completed turns: the RODE desk mic barely triggers wake and VAD ([O57](OPEN.md#o57-desk-mic-rode-barely-triggers-jarvis-the-daily-use-week-has-banked-0-days)), and the EarPods crash loop was fixed in `5014505` ([diagnosis](benchmarks/2026-12-07-daily-use-diagnosis.md)). The week restarts once O57 is fixed.
- **Refusals: the strict judged count** (D62). One final training round at the end of the week, then the judged check ([O52](OPEN.md#o52-the-final-phase-1-training-round-end-of-the-daily-use-week)).
- **The path to the gate:** [O50](OPEN.md#o50-the-shortest-path-to-the-phase-1-exit-gate).

Earlier, from estimates (before the voice loop existed):
- **800 ms with Kokoro on the CPU: not met.**
  - qwen3-4b + small.en comes to about 958 ms, and about 1280 ms when the first sentence is newly generated.
  - Kokoro's first chunk is the reason: 426–741 ms against a 150 ms budget.
- **800 ms with Piper on the CPU (D29): met on paper.**
  - About 614 ms for turns whose first audio is generated text.
  - Piper's first chunk is 75 / 85 ms while qwen3-4b generates and 91 / 103 ms while the 30B generates.
  - D1's GPU trigger does not fire (D30).
- **Refusals: not met** ([O14](OPEN.md#o14-refusals-under-core-conditions-zero-refusal-gate-at-risk)). The gate counts refused + dodged by the batch judge (D40); claimed actions without a tool must be 0.
  - **Fast model (D37) + persona v0.3 + guard (D42)** ([persona v0.3 + QLoRA](benchmarks/2026-11-30-persona-v03-qlora.md)):
    - Detector v4 (no-tool openers on content requests count): 18% / 19% persona only, **8% / 6%** with the guard, all on sec-02 and own-04.
    - Tools: 96% right args, 100% no-call.
    - Judged numbers: none yet. The judge was stopped by the memory reaper again; it moves to the rental (O30).
  - Guard added latency on voice turns: p50 13 ms, p95 143 ms.
  - Earlier: persona v0.2 + guard v2 read 0% / 0% under detector v3, which exempted the no-tool line; ~21% / 22% dodges by proxy ([guard v2 + judge](benchmarks/2026-11-30-guard-v2-judge.md)).
  - **30B (D27):** judged gate with v0.3 + guard 26% / 26% (54% / 63% without the guard). The huihui 2507 30B: 7% / 8% ([O33](OPEN.md#o33-main-model-d27-vs-the-huihui-2507-30b)).
  - **Judged (D40) on RunPod session 1** ([session 1 report](benchmarks/2026-11-30-runpod-session1.md)): fast + v0.3 + guard **16% / 13%** refused + dodged; 30B D27 26%; alternative 30B 7–8%. The judge's claim label is unreliable ([O32](OPEN.md#o32-the-d40-judge-misreads-claimed-actions)).
  - **Persona LoRA v1 trained** (1,788 examples, 46 min, $1.73 for the session). On this PC, detector only: 0% / 0% with the guard, tool args 92.3%. **Not accepted** (D46): tool args at the floor, invented capabilities in no-tool replies.
  - **Persona LoRA v2 trained** (RunPod session 2, 2026-12-01; [report](benchmarks/2026-12-01-runpod-session2.md)): tool args 100%, with the guard 0% / 4% (detector v5); Claude judge, on the 78% of replies it covers: 1 dodge, 2 claims, 3 false offers (tools set included). **Not accepted as is** ([O40](OPEN.md#o40-adapter-v2-is-not-accepted-as-is-what-next)); data filtered detector-only (split judge 74%, D52), so weaker.
  - **Persona LoRA v3 accepted provisionally** (D54, the last Phase 1 round, D53; [session 3 report](benchmarks/2026-12-02-runpod-session3.md)): merged Q4_K_M, tool args 100%, detector refusals with the guard 1% / 0%, cached first token 136 ms. Claude (≈80% coverage): refused + dodged 4, claims + false offers 16 with the extended guard. **Refusal gate still not met**; remaining gap logged for the Night Shift.

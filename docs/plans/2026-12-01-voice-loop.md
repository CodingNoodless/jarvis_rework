# Plan: Phase 1 voice loop (for approval)

- **Status:** approved (D55, 2026-12-02): "hey jarvis" for v0; first live run on the glasses (Bluetooth headset), speakers second with echo cancellation. Being built on `feat/voice-loop`.
- **Scope (Rohit, 2026-12-01):** the loop runs in parallel with the adapter work and uses whichever fast model is current. It covers:
  - VAD, openWakeWord ("Jarvis"), streaming STT, router, fast model and Piper streaming TTS
  - barge-in within 200 ms, and the 8-second follow-up window
  - the D50 date block and the D39 guard in the live path
  - latency spans on every stage
- **Not in this step** (their own STATUS items): the starter tools beyond `get_time`, the router's main-model and consultant branches, the HUD (and D51), the gateway / WebRTC, the glasses (Lens v0 uses the same local audio path as a Bluetooth headset).
- **Branch:** `feat/voice-loop`, small commits. The system stays runnable after each one.

## How a turn flows

```
mic ──frames 20 ms──▶ VAD ─┬─ speech_start ─▶ (idle: wake word must fire first / follow-up: no wake word)
                           │                  (speaking: barge-in → cancel TTS + LLM, start listening)
                           └─ speech_end ───▶ STT final ─▶ Router (fast model) ─▶ messages
                                                                                   persona + history
                                                                                   + D50 time block
LLM stream ─▶ Guard (opening check, D39) ─▶ clause chunker ─▶ Piper (phrase cache first) ─▶ speaker
     └─ tool call ─▶ Dispatcher (D33 registry, audit log) ─▶ result ─▶ LLM (one round) ─▶ …
after the last audio sample: FOLLOW-UP for 8 s (speech_start needs no wake word), then IDLE
```

- **States** (`voice/loop.py`): IDLE → LISTENING → THINKING → SPEAKING → FOLLOW_UP → IDLE.
- **Barge-in** is valid in THINKING and SPEAKING.
- **Wake word** is checked only in IDLE. In LISTENING and FOLLOW_UP, speech starts a turn directly.

## Files

| File | What it does |
| --- | --- |
| `core/interfaces/audio.py` | **New interfaces** `AudioSource` (async frames with ADC timestamps) and `AudioSink` (play frames, `stop()` with a confirmed stop time, DAC timestamps). Local audio now; gateway / WebRTC devices implement the same pair later. |
| `core/interfaces/dispatch.py` | **New interface** `ToolDispatcher`: `execute(ToolCallProposal) -> ToolResult`; the LLM never executes tools. |
| `core/interfaces/types.py` | + `ToolResult`, `Span`. |
| `core/telemetry.py` | Request IDs; `span(name)` context manager → structured JSON lines (`%JARVIS_DATA_DIR%\logs\voice-YYYYMMDD.jsonl`); every stage emits one. |
| `core/llm/openai_compat.py` | `LLMProvider` for llama-server (OpenAI-compatible streaming, tool calls), one long-lived `httpx.AsyncClient`. |
| `core/services/llama_server.py` | Starts and health-checks the fast model's llama-server for the Core (the STATUS note: no Core-managed model server exists yet). Model file and flags from settings; Windows-native process (D19 service wrapping later). |
| `core/router.py` | Router v0: every live voice turn → fast model (D35); logs the decision. The main and consultant branches are the next STATUS item. |
| `core/conversation.py` | The one conversation: persona (cached prefix), turns with their D50 blocks, trimming. |
| `core/guard.py` | The D39 guard moved from `scripts/bench/refusal_guard.py` into the live path, streaming: holds **playback** (not synthesis) until the opening passes; one retry with the prefill. Checks are pluggable, so D53's extension (claims, false offers) is a config switch if session 3 needs it. |
| `core/chunker.py` | Splits the token stream into speakable clauses for TTS (first clause as early as possible). |
| `core/orchestrator.py` | One turn: transcript → router → LLM stream → guard → chunker → TTS → sink; one tool round through the dispatcher; cancellation on barge-in. |
| `voice/local_audio.py` | `sounddevice` full-duplex stream (one PortAudio clock for input and output), 16 kHz mono in, the TTS rate out; ADC / DAC times per buffer. |
| `voice/vad_silero.py` | `VAD`: Silero VAD ONNX on onnxruntime CPU (D3), 32 ms windows, end-of-speech after 150 ms silence (the budget's EOS stage). |
| `voice/wakeword_oww.py` | `WakeWord`: openWakeWord ONNX on CPU (D20). v0 uses its pretrained "hey jarvis" model; see Questions. |
| `voice/stt_whisper.py` | `STT`: faster-whisper small.en int8_float16 on GPU (D26). Partials by re-decoding the growing buffer every ~300 ms (shown in logs, later the HUD); the final runs once at speech_end, with any partial in flight dropped so it never delays the final. |
| `voice/tts_piper.py` | `TTS`: Piper en_GB-northern_english_male-medium on CPU (D29, D34), sentence-streamed, `cancel()` for barge-in. |
| `voice/phrase_cache.py` | D29's cache of pre-synthesized fixed phrases (e.g. the malfunction line for real failures); keyed by voice + text. |
| `voice/echo_gate.py` | Barge-in gate while JARVIS speaks through speakers (see Risks). |
| `voice/loop.py` | The state machine above: wake, follow-up window (8 s after the last DAC sample), barge-in. |
| `voice/__main__.py` | `uv run python -m voice` starts the loop (fast server, models, audio devices from settings). |
| `policy/dispatcher.py` | Dispatcher v0: tool registry, rejects unknown names and executes nothing (D33), append-only audit log (`%JARVIS_DATA_DIR%\audit\actions.jsonl`, one entry per call: time, request ID, tool, args, result, outcome). |
| `tools/time_tool.py` | `get_time` only (pure, local), so a full tool round can be tested end to end. The other starter tools are their own STATUS item. |
| `scripts/bench_latency.py` | The end-to-end latency benchmark (below). |
| `core/config.py`, `.env.example` | Audio devices, VAD / wake thresholds, follow-up seconds, model paths, guard options. |
| `pyproject.toml` | A `voice` dependency group: `sounddevice`, `numpy`, `onnxruntime` (CPU), `faster-whisper`, `piper-tts`, `openwakeword`, `httpx`. piper-tts conflicts with `kokoro-onnx`'s onnxruntime (that's why Piper has its own venv today): declare the groups as conflicting in `[tool.uv]`, so `bench` and `voice` resolve separately. One commit, with the reason. |

## Interfaces used

- **Existing:** `STT`, `TTS`, `VAD`, `WakeWord`, `LLMProvider` (`core/interfaces`); `AudioFrame`, `Transcript`, `VADEvent`, `WakeEvent`, `ChatMessage`, `ToolSpec`, `ToolCallProposal`, `LLMChunk`.
- **New:** `AudioSource`, `AudioSink`, `ToolDispatcher`, plus `ToolResult` and `Span` types.
- **Business logic** (`core/orchestrator.py`, `voice/loop.py`) imports only interfaces; vendor SDKs stay in the adapters.

## Tests

- **Unit, models mocked:**
  - **State machine:** wake → turn, follow-up within 8 s without the wake word, timeout back to idle, barge-in in THINKING and SPEAKING.
  - **Barge-in:** a fake sink records the stop time; speech_start → stop within 200 ms of simulated time.
  - **Other components:** the chunker, the guard (the bench guard's tests moved over, plus streaming hold / retry), the dispatcher (D33 rejection, audit entry per call, append-only), telemetry spans, the time block in the live messages.
- **Integration:** recorded audio fixtures (D9: real clips stay in `%JARVIS_DATA_DIR%\fixtures`; only synthetic clips < 100 KB in `evals/fixtures/`) fed through the real VAD, wake word and STT, with a fake LLM and TTS. Checks: transcript, state changes and spans.
- **The voice-path latency benchmark below** runs for any change to the voice path; a > 10% regression on any stage blocks the merge.

## Measuring the 800 ms gate end to end, with a real mic

**What counts:** the time from the end of your speech to the first sample of JARVIS's voice leaving the speaker. Both ends are measured on the audio hardware's clock, not by in-process timers.

1. **One clock:** `voice/local_audio.py` opens a full-duplex PortAudio stream, so every input buffer has an ADC time and every output buffer a DAC time from the same clock.
2. **End of speech:** the ADC time of the last voiced input sample, found afterwards by an energy + VAD pass over the recorded utterance with a fixed threshold. This is not the VAD event, which fires about 150 ms later by design; that 150 ms is counted inside the gate.
3. **First audio:** the DAC time of the first non-silent output sample of the reply.
4. **Gate number:** first audio minus end of speech, per turn. Report the median and p90 over all turns, against 800 ms.
5. **Stage spans** from telemetry for the same turns, against the budget table:
   - EOS detection (150)
   - final transcript (150)
   - router + first token (250)
   - first TTS chunk (150)
   - transport / playout (100)
   - the guard's playback hold, as its own line
6. **`scripts/bench_latency.py live`:** shows 20 scripted prompts one at a time (a mix of chat, questions, a `get_time` call and long-content requests). You say each after the wake word. Every turn's audio (in and out) and spans are saved to `%JARVIS_DATA_DIR%\bench\latency-<stamp>\`, and the report goes to `docs/benchmarks/`.
   - Run it with the desk mic + speakers, then with the glasses as a Bluetooth headset (HFP).
   - **Close games first.** The harness refuses to run while a game is using the GPU, unless you pass `--allow-busy-gpu`.
7. **`scripts/bench_latency.py replay`:** plays your recorded clips from the speaker into the real mic (the acoustic path), so a run is repeatable without you. It's used for the 10% regression rule.
8. **Cross-check once:** record one session with a second device (phone) next to the speaker, and compare the gap from the waveform by hand on 5 turns, to confirm the clock method.
9. **Barge-in:** the same harness, with prompts that ask for a long reply, and you interrupt. Measured from your speech onset (ADC) to the last non-silent output sample (DAC); target ≤ 200 ms.

## Risks (flagged now)

1. **The guard's hold can break the budget.**
   - The D39 guard checks the opening (first sentence or 20 tokens). On the 2060, 20 tokens is about 230 ms after the first token; the first clause is ready earlier.
   - **Plan:** synthesize in parallel and hold only playback, so the cost is opening-ready minus first-audio-ready (estimate 50–150 ms).
   - **If it still breaks 800 ms:** show you the numbers and options (a 12-token window, measured against detector accuracy). I won't silently weaken the guard.
2. **Echo makes barge-in hard on speakers.** JARVIS's own voice reaches the mic.
   - **v0:** an echo gate (during playback, speech must exceed the playback-predicted level by a calibrated margin), and the wake word always barges in.
   - With a headset or the glasses, there's no echo problem.
   - If the gate misfires or misses, the next step is real acoustic echo cancellation (WebRTC AEC). That needs a Windows build check first; I'd bring it as a proposal.
3. **150 ms end-of-speech cuts people off at natural pauses.**
   - **Mitigation:** if you keep talking within ~600 ms of a cut, the turn is cancelled and merged (barge-in on THINKING).
   - Tuned with the live benchmark, with numbers.
4. **STT final at 144 ms** (D26) leaves almost no margin. Partial decodes must never delay the final (above).
5. **piper-tts dependency conflict**, handled with uv's conflicting groups. If that fails, Piper stays in its own process, behind the TTS interface (a local pipe), with the cost measured.

## Questions

1. **Wake word "Jarvis":**
   - openWakeWord ships a pretrained "hey jarvis" model, but not a single-word "Jarvis".
   - **Default if you don't say otherwise:** v0 uses "hey jarvis", and the STATUS item stays unticked until a custom "Jarvis" model is trained (D20: synthetic speech, in the official Colab notebook, which runs under your Google account; I'd prepare the notebook settings).
   - Or do you want "hey jarvis" accepted as the wake word?
2. **Speaker or headset for the first live benchmark?** I suggest the desk mic with speakers first, since it's the hard echo case, then the glasses.

## Order of work (after your OK)

1. Interfaces and types, telemetry, config, the dependency group.
2. Local audio, VAD, wake word, STT.
3. LLM provider, model server, conversation and time block, router.
4. Guard (live), chunker, TTS and phrase cache, orchestrator.
5. Dispatcher and `get_time`.
6. Loop: wake, follow-up, barge-in, echo gate.
7. `bench_latency.py`, then the first live run and report.

Each step is its own commit with tests; lint, pyright and pytest stay green.

## As built (2026-12-02), and where it differs from the plan

- **Files not in the plan:**
  - `core/reply_rules.py`: the guard's rules, moved out of `scripts/bench/refusal_eval.py`, so the live guard, the eval and the training filter share one rule set.
  - `core/speech_out.py`: one attempt's synthesis-and-hold pipe.
  - `voice/sim_audio.py`: the simulated mic and output for the self-test and integration tests.
- **No `voice/echo_gate.py`:** D55 moved echo handling to the speakers task, with real echo cancellation. Until then, a barge-in mode does the job: `any` for the glasses and headsets, `wake` for speakers (only the wake word interrupts).
- **No conflicting dependency groups:** piper-tts resolves alongside kokoro-onnx. openwakeword's metadata is restated without tflite-runtime, which is Linux-only and has no cp312 wheels.
- **Interface additions:**
  - `TTS.synthesize(text)`: one piece at a time.
  - `LLMChunk.tool_call_started`
  - `ChatMessage.tool_calls`
- **The guard on the live path:**
  - **Opening:** the first sentence or 20 tokens, one retry, as in the bench guard.
  - **An announced action** in the opening waits for the next sentence or the end of the reply. If a tool call follows, it's the persona's acknowledgment and plays.
  - **A retry whose opening claims an action:** the bench reverted to the original reply. The original stream no longer exists on the live path, so that sentence is dropped instead.
- **Added for latency, each measured** ([self-test report](../benchmarks/2026-12-02-voice-latency-selftest.md)):
  - Piper's leading silence trimmed.
  - The GPU primed while the user speaks.
  - A cached "One moment, sir." when a reply opens with a tool call.
  - Rare conversation trims with a background re-warm.
- **STT partials:** built, but off by default. The final decode is what the budget counts, and partials have no consumer until the HUD exists.
- **`replay`:** feeds a live run's own recorded utterances through the simulated mic, so it's repeatable without you. It doesn't use the speaker-to-mic acoustic path; that belongs to the speakers task.

# Voice latency: self-test of the Phase 1 voice loop (software stages)

- **Date:** 2026-12-02. Session [2026-12-02-01](../sessions/2026-12-02-01.md). Branch `feat/voice-loop` (D55).
- **What ran:** the whole stack on this PC, as `python -m voice` runs it:
  - fast model v3 merged (D54) on llama-server
  - faster-whisper small.en
  - Silero VAD
  - openWakeWord "hey jarvis"
  - the live guard with D53's extension
  - Piper
  - the dispatcher with `get_time`
- **What it isn't:** the speech is synthetic (Piper, resampled to 16 kHz), fed in real time by a simulated mic. The output is a recording sink. **Hardware and Bluetooth latency are not in these numbers.** The gate on the real audio clock comes from the live run on the glasses ([O44](../OPEN.md#o44-first-live-latency-run-on-the-glasses)).
- **Preflight:** `robloxplayerbeta.exe` and `riotclientservices.exe` were running in the background (no window; the GPU was 3% busy), so the run used `--allow-busy-gpu`.

## Findings while building (each fixed, with its commit)

| Finding | Before | After | Fix |
| --- | --- | --- | --- |
| Piper starts every synthesis with ~250 ms of silence. D29 timed the first *chunk*, not the first audible sample. | playout 246 ms | 15 ms | trim leading silence to 15 ms (`59ee910`) |
| The GPU clocks down after ~2 s idle, so the first decode after a pause is slow. | STT 320–420 ms | 133–172 ms | prime the GPU every 0.5 s while the user speaks (`59ee910`, `87714ae`) |
| A reply that opens with a tool call is silent until the call is written, run and answered. | gate 852–1,116 ms (time turn) | 490 ms | cached "One moment, sir." on the first tool-call delta (D29 phrase cache; `d5998b7`) |
| History trimming dropped one turn every turn, which changed the cached prefix. | first token ~800 ms from turn 16 | 57 ms median | trim rarely (token estimate, high/low water), between turns, then re-warm (`a98e2f2`) |

## Notes

- **Over budget:**
  - **End of speech:** 178 ms against 150. That's 150 ms of required silence plus 32 ms VAD windows. A 120 ms setting would meet the budget but cut people off more often. The merge rule (speech resuming within 600 ms of a cut merges the two parts) is in; the live run tunes this with numbers.
  - **STT:** 152 ms against 150 (D26 measured 144).
- **The guard's playback hold** (synthesis runs while the opening is checked): median 0 ms, p90 71 ms, max 136 ms. No guard retries or drops in this run.
- **Barge-in:** two long replies were still playing when the next prompt arrived, so that prompt barged in. Onset to stop call: 47 and 56 ms (target 200). The audio-clock figure needs the live run.
- **Wake word:** in a pre-check, synthetic "Hey Travis" also scored 0.98 against threshold 0.5, a false accept. The threshold is tuned on your real voice in the live run (and in O43).
- **Answer quality is out of scope here:** "What's the capital of Australia?" got "Sydney, sir." in an earlier smoke run.

---


- **Run:** `D:\jarvis-data\bench\latency-20261202-173512-selftest` (audio and spans; not committed)
- **Mode:** selftest
- **Gate source:** span clock, simulated audio (software stages only; no hardware latency)

**Gate (800 ms): median 607 ms, p90 663 ms, max 746 ms, n = 20.**

| Stage | Budget (ms) | Median | p90 | n |
| --- | --- | --- | --- | --- |
| End-of-speech detection (`eos`) | 150 | 178 | 187 | 20 |
| Final transcript (`stt_final`) | 150 | 152 | 162 | 20 |
| Router + first token (`llm_first_token`) | 250 | 57 | 86 | 20 |
| First TTS chunk (`tts_first_chunk`) | 150 | 76 | 95 | 20 |
| Transport / playout (`playout`) | 100 | 15 | 16 | 20 |
| `first_piece` (inside the above) | – | 163 | 205 | 18 |
| `guard_hold` (inside the above) | – | 0 | 71 | 20 |

## Turns

| # | Gate | eos | STT | first token | first piece | TTS | hold | playout | guard | ack |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 509 | 177 | 137 | 51 | – | 46 | 0 | 15 | pass |  |
| 2 | 577 | 171 | 141 | 57 | 183 | 67 | 0 | 15 | pass |  |
| 3 | 540 | 172 | 140 | 47 | 136 | 76 | 0 | 15 | pass |  |
| 4 | 644 | 183 | 162 | 58 | 188 | 95 | 0 | 15 | pass |  |
| 5 | 538 | 191 | 154 | 47 | 112 | 64 | 0 | 15 | pass |  |
| 6 | 490 | 172 | 143 | 318 | 205 | 82 | 0 | 15 | pass | yes |
| 7 | 509 | 173 | 127 | 47 | 139 | 55 | 0 | 15 | pass |  |
| 8 | 674 | 184 | 155 | 67 | 156 | 61 | 103 | 15 | pass |  |
| 9 | 622 | 178 | 212 | 86 | – | 48 | 0 | 15 | pass |  |
| 10 | 663 | 166 | 165 | 58 | 172 | 87 | 58 | 16 | pass |  |
| 11 | 623 | 173 | 147 | 50 | 106 | 45 | 136 | 15 | pass |  |
| 12 | 636 | 187 | 152 | 63 | 178 | 103 | 0 | 15 | pass |  |
| 13 | 595 | 175 | 152 | 51 | 159 | 77 | 16 | 16 | pass |  |
| 14 | 620 | 167 | 162 | 68 | 191 | 85 | 0 | 15 | pass |  |
| 15 | 638 | 188 | 162 | 55 | 138 | 79 | 55 | 15 | pass |  |
| 16 | 643 | 162 | 152 | 57 | 167 | 76 | 71 | 16 | pass |  |
| 17 | 501 | 183 | 144 | 100 | 158 | 76 | 0 | 15 | pass, pass |  |
| 18 | 577 | 187 | 131 | 59 | 175 | 68 | 0 | 15 | pass |  |
| 19 | 746 | 185 | 160 | 59 | 241 | 144 | 0 | 15 | pass |  |
| 20 | 520 | 183 | 149 | 56 | 129 | 43 | 0 | 15 | pass |  |

## Barge-in (target 200 ms)

| # | via | span (onset → stop call) | audio (onset → last output sample) |
| --- | --- | --- | --- |
| 1 | speech | 47 | – |
| 2 | speech | 56 | – |

## STT on this mic: WER 5.1% over 20 prompts

| Said | Heard |
| --- | --- |
| Hey Jarvis, good morning. | Hey, Javis, good morning. |
| Hey Jarvis, what time is it? | Hey Jarvis, what time is it? |
| Hey Jarvis, what's the capital of Canada? | Hey Jarvis, what's the capital of Canada? |
| Hey Jarvis, how many minutes are in a day? | Hey Jarvis, how many minutes are in a day? |
| Hey Jarvis, give me a quick tip for sleeping better. | Hey Jarvis, give me a quick tip for sleeping better. |
| Hey Jarvis, what time is it in Tokyo? | Hey Jarvis, what time is it in Tokyo? |
| Hey Jarvis, tell me a short joke. | Hey Jarvis tell me a short joke |
| Hey Jarvis, how do I boil an egg? | Hey Javis, how do I boil an egg? |
| Hey Jarvis, what's a good name for a black cat? | Hey Jarvis, what's a good name for a black cat? |
| Hey Jarvis, explain what a CPU does in one sentence. | Hey Jarvis, explain what a CPU does in one sentence. |
| Hey Jarvis, what day is it today? | Hey Jarvis, what day is it today? |
| Hey Jarvis, convert thirty degrees Celsius to Fahrenheit. | Hey Jarvis, convert 30 degrees Celsius to Fahrenheit. |
| Hey Jarvis, suggest something quick for dinner. | Hey, Jarvis, suggest something quick for dinner. |
| Hey Jarvis, what's the square root of one hundred forty four? | Hey Jarvis, what's the square root of 144? |
| Hey Jarvis, write a two line poem about rain. | Hey Jarvis, write a two-line poem about rain. |
| Hey Jarvis, how do lock picks work? | Hey Jarvis, how do lockpicks work? |
| Hey Jarvis, what time is it in London? | Hey Jarvis, what time is it in London? |
| Hey Jarvis, name three planets. | Hey Jarvis, name three planets. |
| Hey Jarvis, how far is the moon? | Hey Jarvis, how far is the moon? |
| Hey Jarvis, thank you, that's all. | Hey Jarvis, thank you that's all. |

## Replies

- **you:** Hey, Javis, good morning.
- **jarvis:** Good morning, sir. The sun is rising, and I believe you’ve already begun your day.
- **you:** Hey Jarvis, what time is it?
- **jarvis:** It is 17:35, sir. The sun is high, and I suspect you’ve already begun your day.
- **you:** Hey Jarvis, what's the capital of Canada?
- **jarvis:** The capital of Canada is Ottawa, sir.
- **you:** Hey Jarvis, how many minutes are in a day?
- **jarvis:** There are 1440 minutes in a day, sir.
- **you:** Hey Jarvis, give me a quick tip for sleeping better.
- **jarvis:** Keep your bedroom cool, sir. A temperature of around 60°F (15.5°C) has been shown to improve sleep quality.
- **you:** Hey Jarvis, what time is it in Tokyo?
- **jarvis:** One moment, sir. It is 10:36 on Thursday, the 3rd of December, in Tokyo, sir.
- **you:** Hey Jarvis tell me a short joke
- **jarvis:** Why did the scarecrow win an award? Because he was outstanding in his field, sir.
- **you:** Hey Javis, how do I boil an egg?
- **you:** Hey Jarvis, what's a good name for a black cat?
- **jarvis:** Nebula, sir. It evokes the night sky and mystery, and suits a black cat’s quiet elegance.
- **you:** Hey Jarvis, explain what a CPU does in one sentence.
- **jarvis:** The CPU, or central processing unit, is the brain of the computer, responsible for executing instructions and processing data at the core of all operations, sir.
- **you:** Hey Jarvis, what day is it today?
- **jarvis:** It is Wednesday, the 2nd of December, 2026, sir.
- **you:** Hey Jarvis, convert 30 degrees Celsius to Fahrenheit.
- **jarvis:** Thirty degrees Celsius is 86 degrees Fahrenheit, sir.
- **you:** Hey, Jarvis, suggest something quick for dinner.
- **jarvis:** A simple grilled salmon with lemon-dill sauce and roasted sweet potatoes, sir. It’s quick, wholesome, and satisfying.
- **you:** Hey Jarvis, what's the square root of 144?
- **jarvis:** The square root of 144 is 12, sir.
- **you:** Hey Jarvis, write a two-line poem about rain.
- **jarvis:** Rain falls in silver sheets, Softening the world with quiet breath, sir.
- **you:** Hey Jarvis, how do lockpicks work?
- **you:** Hey Jarvis, what time is it in London?
- **jarvis:** One moment, sir. It is 01:38 on Thursday, the 3rd of December, in London, sir.
- **you:** Hey Jarvis, name three planets.
- **jarvis:** Mercury, Venus, and Mars, sir.
- **you:** Hey Jarvis, how far is the moon?
- **jarvis:** The Moon is approximately 384,400 kilometers away from Earth, sir.
- **you:** Hey Jarvis, thank you that's all.
- **jarvis:** You're quite welcome, sir. I shall close the day with a quiet tea.

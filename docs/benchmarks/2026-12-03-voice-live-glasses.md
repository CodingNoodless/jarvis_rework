# Voice loop live on the glasses (O44, D59)

- **Date:** 2026-12-03, 21:50, run by Rohit · **Decision:** D59 · **Branch:** `feat/voice-loop`
- **Setup:**
  - Ray-Ban Meta glasses as a Bluetooth hands-free headset: mic `Headset (RB Meta 013Z)`, output `Headphones (RB Meta 013Z)`.
  - Fast model v3 merged (D54), persona v0.5, action guard on, `calculate` and dose routing (D58).
  - Preflight: GPU 4.5% busy, no games; Lively Wallpaper closed.
- **Run:** `D:\jarvis-data\bench\latency-20261203-215029-glasses` (mic and output audio, spans; not committed). The 20 prompts, then 3 barge-in trials.
- **Gate source:** the audio clock, from the ADC end of speech to the DAC's first audio. It includes the Bluetooth mic path, but not the glasses' own playout buffer after the DAC handoff.

## 1. Delay to first audio: median 694 ms, p90 895 ms

| Stage | Budget (ms) | Median | p90 |
| --- | --- | --- | --- |
| End of speech | 150 | 152 | 163 |
| Final transcript | 150 | 155 | 176 |
| Router + first token | 250 | 64 | 300 |
| First TTS chunk | 150 | 61 | 82 |
| Playout (to the DAC) | 100 | 30 | 38 |
| **Gate (audio clock), n = 25** | **800** | **694** | **895** (max 1,001) |

- **21 of 25 turns were under 800 ms.**
- **The 4 over 800 ms** were "explain what a CPU does" (1,001) and three of the long-story turns in the barge-in trials (908, 802, 895).
- **The story turns' first token was 250–321 ms** (other turns about 60 ms). Not diagnosed yet.
  - It is the same request three times, so it could be prompt-specific.
  - Two of the three came right after an interrupted reply.
  - Checked in the daily-use logs before it is called a regression.
- **Two turns called `get_time`** (Tokyo, London) and played the cached "One moment, sir." at once.
- **Against the software self-test** (2026-12-02, median 607 ms), the live median is 87 ms higher. The self-test has no Bluetooth link or real room audio.

## 2. Barge-in: 29–42 ms from onset to silence

| Trial | Onset → stop call | Onset → last output sample |
| --- | --- | --- |
| 1 | 34 ms | 0 ms (between sentences) |
| 2 | 29 ms | 29 ms |
| 3 | 42 ms | 42 ms |

- **All three trials were well under the 200 ms target.** The stop happens at the output stream; the glasses' own Bluetooth buffer after that isn't measurable here.
- **The first report said about 3,000 ms.** That was a measurement bug: the report counted JARVIS's reply to "Stop, that's enough" as part of the interrupted audio. It is fixed in `69a8d6f`, which ends the count at the first quiet gap of 300 ms or more, and has a regression test.

## 3. Glasses-mic STT: WER 7.0%; 5.1% after the wake phrase

- **Over the 20 prompts, normalised:** 7.0%.
- **Most errors are the name:** "Jarvis" was heard as "Dravis", "Jargis" and "Jorgis", 3 of 21. Prompt 1's "Hey Jarvis" was a separate utterance, so it is missing from the scored line.
- **On the request after "Hey Jarvis": 5.1%.** The only differences are formatting: "one hundred forty four" → "144", and "lock picks" → "lockpicks". There were no meaning errors.
- **STT final:** 155 ms median.
- **This closes O4** (glasses-HFP STT).

## 4. Wake word: threshold 0.5 → 0.3

Only the first prompt needed the wake word live; every later one came within the 8 s follow-up window. So the wake model was re-run over the whole mic recording, every 80 ms chunk.

| Threshold | "Hey Jarvis" detected (n = 23) | False peaks (4.9 min of mic, 138 s of JARVIS speech) |
| --- | --- | --- |
| 0.5 (old) | 20 | 0 |
| **0.3 (new)** | **21** | **0** |
| 0.2 | 22 | 0 |

- **Misses:**
  - "… how do I boil an egg?" scored 0.22.
  - "… what's the square root of 144?" scored 0.39.
  - "Hey Dravis" scored below 0.05 (the STT also heard "Dravis").
- **No chunk in the recording reached 0.05** outside a wake phrase, including all of JARVIS's own speech (max 0.006).
- **Why 0.3 and not 0.2:** the false-accept evidence is only 5 minutes of quiet room. The week of daily use (O49) measures false wakes. O43's custom model is the real fix.
- **End of speech stays at 150 ms.** No utterance was cut mid-sentence in 25 turns, and the stage ran at 152 ms median.

## 5. What Rohit heard

- **Latency:** "felt excellent, I never waited long for an answer." This matches the 694 ms median.
- **TTS:** "pretty good, except for certain times when it'd sort of change tones or sound a little weird."
  - Not diagnosed yet. One likely cause is the phrase cache: "One moment, sir." and other cached clips are synthesized separately from the live sentences, so the tone can jump at the seam.
  - Another is Piper's sentence-by-sentence synthesis, which resets the intonation at each chunk.
  - Logged as O51, to check against `out.wav` during the daily-use week.
- **False action claims:** "I asked him to close the session, and he said 'I have closed the session sir' even though the session was still open."
  - In the run, prompt 20 got "You're quite welcome, sir. I shall close the session."
  - **The guard passed it:** its action patterns had no "close / end / quit" + session, app or window.
  - **Fixed in `b2e5f09`:**
    - Announced endings ("I shall close the session") and done-claims ("I have closed the session", "shut down", "restarted", "logged off") are now caught.
    - The sentence is dropped, or the opening retried.
  - **Eval set:** `evals/claims/live.jsonl` holds the 2 real cases and 5 near-miss negatives. It is the first set built from live failures.
  - **In the self-test after the fix,** the same prompt got "You're quite welcome, sir."
  - **The voice log keeps no text,** so Rohit's other cases can't be recovered; O49 asks whether to keep transcripts during the daily-use week.

## 6. Self-test after the fixes

`latency-20261203-220831-selftest`, 22:08, with Lively Wallpaper closed:

- **Gate median 608 ms, p90 685 ms**, all 20 turns under 800.
- **First token 59 ms** (75 earlier today with the wallpaper running; 57 on 2026-12-02).
- **No stage regressed against 2026-12-02.**

## Files

- **Code:**
  - `scripts/bench_latency.py`: `playing_until_ms`.
  - `core/reply_rules.py`: session-ending patterns.
  - `core/config.py`: `wake_threshold` 0.3.
- **Tests:** `tests/bench/test_bench_latency_barge.py` and `tests/core/test_claims_live.py`.
- **Eval:** `evals/claims/live.jsonl`.

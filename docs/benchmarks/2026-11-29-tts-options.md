# TTS options for the 150 ms first-chunk budget

| Option | Short ack | Lead 2 words | **Varied new sentences** (median / p90) | During LLM generation | STT final | First clause | **Generated-first e2e** | ≤ 800 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kokoro-cpu-t8 | 481 | 381 | **741** / 816 | – | 147 | 142 | **1280** | NO |
| kokoro-gpu-exhaustive | 139 | 114 | **275** / 317 | 459 | 150 | 146 | **1005** | NO |
| kokoro-gpu-heuristic | 145 | 116 | **290** / 330 | 462 | 153 | 145 | **1010** | NO |
| piper-cpu | 49 | 27 | **75** / 84 | – | 147 | 142 | **614** | yes |

All in ms. End-to-end = 150 (end of speech, budget) + STT + first clause + TTS + 100 (transport, budget). GPU Kokoro uses its first chunk measured while the LLM is still generating; the others use varied new sentences (each a new input length, as live replies are).

## Kokoro on the 2060 beside qwen3-4b + small.en (kokoro-gpu-exhaustive)

| | Residents only | + Kokoro on GPU |
| --- | --- | --- |
| VRAM in use, GB | 4.78 | 5.76 (peak 5.77 of 6.00) |
| STT final (median) | 147 | 150 |
| LLM voice first token | 142 | 146 |
| LLM first clause | 142 | 146 |
| LLM generation t/s | 86 | 85 (while TTS runs: 78) |

Spill check: VRAM peak within 250 MiB of total.

## Phrase cache

8 acknowledgments pre-synthesized in 3.7 s (460 KiB); lookup median 0.0005 ms.

- Turns that open with a cached acknowledgment: **539 ms** end-to-end (150 + STT 147 + first token 142 + lookup + 100).
- Turns that must speak generated text first: the table above. The cache does not help them.


## Where Kokoro's time goes (profile, one call of "Right away, sir.", CPU, fp32)

| Stage | Median ms |
| --- | --- |
| Phonemization (espeak via phonemizer, as kokoro-onnx 0.6.1 calls it) | 0.07 |
| Voice-style lookup from the .npz | 0.3 |
| Tokenization | < 0.01 |
| **ONNX inference** (18 tokens → 1.9 s of audio) | **491** |
| Silence trim | 0.2 |
| Event loop / stream setup | < 1 |

- **No per-call setup cost.** The ONNX session and espeak are created once when Kokoro loads. Phonemization reuses espeak, so it takes 0.07 ms per call; creating a fresh espeak backend would cost 56 ms, and that doesn't happen.
- **The model itself is the cost.**
  - CPU: Conv 244 ms, Sin 80 ms, STFT 60 ms of the 518 ms kernel time.
  - CUDA: STFT has no GPU kernel and runs on the CPU (51 ms), plus NonZero 17 ms.
- **Time grows with the audio length of the first chunk.** Kokoro synthesizes a whole sentence before it returns any audio. A 3-word acknowledgment (426–481 ms) is therefore its best case. Real first sentences take 741 ms (median) on the CPU.
- **Thread tuning does not help.**

  | Intra-op threads | Inference ms |
  | --- | --- |
  | 1 | 1234 |
  | 4 | 695 |
  | 8 (default; physical cores) | 471 |
  | 16 | 466 |

- **Kokoro on the 2060** reaches 275 ms on new sentences when the GPU is otherwise idle.
  - While qwen3-4b is still generating, which is the normal case in the voice path, it rises to 459 ms.
  - It also leaves VRAM within 250 MiB of full (5.77 of 6.00 GB), which triggers the spill warning.
  - New input lengths cost more than repeated ones (275 vs 139 ms), whichever cuDNN algorithm search is used.

## Voice quality

Samples for listening are in `D:\jarvis-data\bench\tts-options\samples\`: `kokoro-ack/reply.wav`, `piper-ack/reply.wav` and `cache-*.wav`. They are not in the repo.

- **Piper** (en_GB-alan-medium, 22 kHz), by its general reputation (not judged here), is a VITS voice: clear, but flatter and more synthetic than Kokoro, especially in longer sentences.
- **Kokoro** (bm_george, 24 kHz) sounds more natural and has better prosody.

The owner decides by listening; nothing here measures quality.

Commands: `scripts/bench/tts_profile.py`, `scripts/bench/tts_options.py`. GPU Kokoro and Piper run from separate venvs under `D:\jarvis-data\venvs\`, because onnxruntime-gpu and piper-tts conflict with the project's onnxruntime.

## TTS under LLM load (session 03)

Measured with `scripts/bench/tts_contention.py`. Raw files are in `D:\jarvis-data\bench\tts-options\contention-*.json`.

**Method:**
- The 12 varied new sentences are each played twice (n = 24).
- For each one, a streamed generation is started, timing begins 0.3 s after its first token, and then the TTS first chunk is measured.
- "Idle" is the same sentences in the same session with no generation running.

### Piper CPU (en_GB-alan-medium), first chunk on varied new sentences

| LLM generating | Idle (median / p90) | **While generating** (median / p90 / max) | LLM t/s during | Lowest free RAM | ≤ 150 ms |
| --- | --- | --- | --- | --- | --- |
| a. qwen3-4b (GPU), the normal voice case | 68 / 79 | **75 / 85 / 108** | 89.7 | 12.9 GB | yes |
| b. 30B-A3B (experts on CPU, default threads), fast model resident | 69 / 87 | **91 / 103 / 122** | 25.2 | 0.2 GB, **paging** | yes |
| b + main `--threads 6` | 72 / 81 | 92 / 102 / 122 | 23.9 | 0.5 GB, **paging** | yes |
| b + main `--threads 4` | 70 / 82 | **80 / 93 / 116** | 24.2 | 0.45 GB, **paging** | yes |
| b + preempt (abort main generation, then speak; abort time included) | 70 / 81 | 103 / **188** / 691 | 26.8 | 0.8 GB, **paging** | median yes; **p90 no** |

**Reading:**
- **Piper holds its 150 ms budget in both cases.** Even with the 30B generating on the CPU while the machine pages, the median is 91 ms and the p90 103 ms.
- **Capping the main model at 4 threads** recovers most of the gap (80 / 93 ms) at no measurable cost to the 30B: 24.2 vs 25.2 t/s, which is noise while paging.
- **Preemption by aborting the main model's HTTP stream is worse** (p90 188 ms, max 691 ms). The abort waits for llama-server to emit its next token and tear down the slot, and paging stalls make that unpredictable.
- **Proposal: no fix is needed for the budget.** If one is wanted, cap the main model at `--threads 4`. That would be a decision, not logged; see O1.
- **"Live voice always wins"** needs a server-side pause, not a client abort. It belongs with the router work.
- **The 30B rows are paging-affected:** free RAM fell to 0.2–0.8 GB. Their LLM speeds understate the model. The Piper numbers are what this machine does today.
- **Not measured:** the fast model's first token and STT while the 30B generates. Under D28 the 30B is on demand only, but a voice turn can still arrive while it runs.

### Kokoro on the 2060, 2-word lead chunk, while qwen3-4b generates

| Lead text | Idle (median / p90) | **While generating** (median / p90 / max) | LLM t/s during | ≤ 150 ms |
| --- | --- | --- | --- | --- |
| Varied 2-word leads (new input lengths) | 143 / 328 | **317 / 361 / 398** | 74.0 | no |
| Repeated "The lab" (warm shape; the 114 ms case) | 121 / 123 | **296 / 305 / 307** | 74.9 | no |

**VRAM:** 1.66 GB before, peak 5.29 of 6.00 GB with qwen3-4b and Kokoro loaded. That run did **not** include small.en. With STT resident (+0.41 GB, D26) the peak would be about 5.70 GB, inside the spill warning's 250 MiB margin.

**Reading:**
- **The lead chunk doesn't rescue Kokoro.** The 114 ms idle figure becomes about 300 ms as soon as qwen3-4b is generating, because they share the GPU.
- Generation also drops from about 86 to 74 t/s.
- **Kokoro stays out of reach of 150 ms on this GPU,** whether whole-sentence or lead chunk.

## Other Piper voices (session 04)

Every en_GB voice at rhasspy/piper-voices @7d191292 was listed. Male candidates were tested, plus the only en_GB "high" voice, with the same test as alan-medium: 5 fixed texts × 10 and 12 varied new sentences. Run from an idle CPU via `tts_options piper --voice <key> [--speaker <name>]`. Each model was checked against its published sha256.

| Voice (sample-file prefix) | Speaker | Sample rate | Short ack | **Varied new sentences** (median / p90) | ≤ 150 ms |
| --- | --- | --- | --- | --- | --- |
| `piper` = en_GB-alan-medium (**default, D29**) | – | 22.05 kHz | 49 | **75 / 84** | yes |
| `piper-alan-low` | – | 16 kHz | 38 | 52 / 58 | yes |
| `piper-northern_english_male-medium` | – | 22.05 kHz | 42 | 57 / 69 | yes |
| `piper-semaine-medium-spike` | spike | 22.05 kHz | 49 | 64 / 73 | yes |
| `piper-semaine-medium-obadiah` | obadiah | 22.05 kHz | 46 | 76 / 86 | yes |
| `piper-vctk-medium-p226` | p226 | 22.05 kHz | 42 | 63 / 70 | yes |
| `piper-vctk-medium-p232` | p232 | 22.05 kHz | 38 | 53 / 62 | yes |
| `piper-vctk-medium-p258` | p258 | 22.05 kHz | 40 | 58 / 64 | yes |
| `piper-cori-high` (female; the only en_GB "high" voice) | – | 22.05 kHz | 217 | **302 / 336** | **no** |

- **Every medium and low voice clears 150 ms with room to spare** (52–76 ms). They all use the same architecture size, so the differences are noise-level.
- **The "high" tier is about 4× slower** (302 ms) and fails the budget.
- **These numbers are idle.** Under qwen3-4b generation, alan-medium was +7 ms (session 03), and the others should behave similarly.
- **Speakers:**
  - semaine's speakers are prudence, spike, obadiah and poppy. spike and obadiah are the male ones; the corpus voices are acted characters.
  - The VCTK speakers p226, p232 and p258 were chosen as southern-English males from VCTK's speaker metadata as I recall it. The metadata file couldn't be fetched to confirm (three mirrors returned 404), so check by ear.
- **Not tested:**
  - aru-medium: 12 speakers with no gender metadata in the voice config.
  - alba, jenny_dioco and southern_english_female: female voices.

Samples are in `D:\jarvis-data\bench\tts-options\samples\`, as `<prefix>-reply.wav` (two-sentence reply) and `<prefix>-ack.wav` ("Right away, sir."), for example `piper-vctk-medium-p232-reply.wav`. Compare them with `piper-reply.wav` (alan-medium) and `kokoro-reply.wav`.

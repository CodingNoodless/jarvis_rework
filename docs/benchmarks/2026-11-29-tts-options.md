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

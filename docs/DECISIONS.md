# Decision log

One line per change to the locked plan or per major technical choice. Newest first.
Format: `YYYY-MM-DD — what changed — why — evidence`. From D25 on, every entry ends with an evidence link
(report, session note or commit). Proposals and questions waiting on the owner live in [OPEN.md](OPEN.md) until approved.

- 2026-11-29 — D30 D1's GPU-upgrade trigger does not fire: Piper (D29) meets the 800 ms gate, and preferring Kokoro's sound is not a trigger (closes O7) — owner's ruling; fast model + STT use 532 ms, the earlier miss was CPU Kokoro — evidence: [OPEN O7](OPEN.md#o7-does-the-d1-gpu-upgrade-trigger-apply-when-tts-misses-800-ms), [TTS report](benchmarks/2026-11-29-tts-options.md), [session](sessions/2026-11-29-04.md)
- 2026-11-29 — D29 Phase 1 TTS is Piper on CPU (en_GB-alan-medium, rhasspy/piper-voices @7d191292) behind the TTS interface, plus a phrase cache of pre-synthesized acknowledgments; Kokoro (bm_george) stays behind the interface as the preferred voice to bring back once GPU headroom allows (owner listened: Piper acceptable, Kokoro much better); keeps TTS on CPU (D3) — first chunk 75 ms (p90 85) on new sentences while qwen3-4b generates and 91 ms while the 30B generates; generated-first turns about 614 ms end to end vs 800; Kokoro best case 275 ms GPU idle, 741 ms CPU (closes O1) — evidence: [TTS report](benchmarks/2026-11-29-tts-options.md), [session 02](sessions/2026-11-29-02.md), [session 03](sessions/2026-11-29-03.md)
- 2026-11-29 — D28 Until the 64 GB decision (O2): the 30B main model (D27) runs on demand only, never kept loaded on 32 GB, and the fast model (D25) handles every voice turn; the 30B never goes on the live voice path, because its prompt processing (81 t/s, 18.9 s first token for a 2k-token prompt) is CPU-bound expert compute that more RAM won't speed up — loaded beside the voice stack it pushed free RAM to 0.1 GB — evidence: [RAM plan](benchmarks/2026-11-29-ram-plan.md), [models](benchmarks/2026-11-29-models.md), [session](sessions/2026-11-29-03.md)
- 2026-11-29 — D27 Main model is qwen3-30b-a3b-abliterated Q4_K_M (mradermacher/Qwen3-30B-A3B-abliterated-GGUF @5eed9fdf), llama.cpp fit placement (expert weights on CPU) — main rule: blind ranking Z > Y > X (14B > 30B-A3B > hermes3-8B); the 14B is excluded at 6.5 tok/s (< 8), so the top eligible model wins: 20.9 tok/s in use (measured while paging on 32 GB), 73% tool args, 0/20 refusals; daily-use RAM plan still pending — evidence: [models](benchmarks/2026-11-29-models.md), [blind review](benchmarks/2026-11-29-blind-review.md), [session](sessions/2026-11-29-02.md)
- 2026-11-29 — D26 Phase 1 STT is faster-whisper small.en (Systran @d1d751a5, int8_float16) on GPU; large-v3-turbo (dropbox-dash @0a363e91) stays as the fallback behind the STT interface — same 1.3% WER on the desk-mic clips at 144 vs 258 ms to final; glasses-hfp clips still to record (O4) — evidence: [models](benchmarks/2026-11-29-models.md), [session](sessions/2026-11-29-02.md)
- 2026-11-29 — D25 Fast model is qwen3-4b-abliterated Q4_K_M (mradermacher/Qwen3-4B-abliterated-GGUF @464211e8), fully on GPU — fast-model rule: all three candidates met 250 ms voice first token (152 / 42 / 85 ms); best tool-argument accuracy 90% vs 13% and 13%, 0/20 refusals — evidence: [models](benchmarks/2026-11-29-models.md), [session](sessions/2026-11-29-01.md)
- 2026-11-29 — D24 No Docker Desktop: "no WSL" (D10) includes its docker-desktop distro; nothing in Phases 1–2 needs containers, and container-based work (sandbox included) moves to the Phase 3 dedicated box — owner's choice
- 2026-11-29 — D23 SpeechBrain ECAPA models are fetched in copy mode, not symlinks — Windows symlink creation fails without admin rights
- 2026-11-29 — D22 InsightFace (Phase 5) is built with VS Build Tools, or its ONNX models run directly — needs a C++ compiler on Windows
- 2026-11-29 — D21 Night Shift LoRA training (Phase 5) is deferred to the Phase 3 dedicated box or cloud burst — tooling is Linux-first and 6 GB VRAM is too small
- 2026-11-29 — D20 openWakeWord runs on Windows via its ONNX backend; training uses the official Colab notebook (synthetic audio only, no personal data) or the Phase 3 box — training pipeline is Linux/Colab-only
- 2026-11-29 — D19 Docker Compose is replaced by native Windows services (NSSM or WinSW) — Compose needs Docker Desktop (D24)
- 2026-11-29 — D18 Home Assistant runs on a Raspberry Pi 5; ESPHome, Zigbee2MQTT and Mosquitto run natively — HA OS/Supervised is Linux-only, and offline mode needs HA alive when the Core is down
- 2026-11-29 — D17 Memory store is native Postgres 16 + pgvector built once with VS Build Tools at a pinned version (Phase 2); Qdrant (native binary) is the fallback — pgvector ships no Windows binaries
- 2026-11-29 — D16 Durable missions run on the Temporal dev server natively for one user; revisit at Phase 3 — the production server is normally Docker/Linux
- 2026-11-29 — D15 Celery is dropped; jobs run on Temporal (dev server, SQLite) plus APScheduler — Celery is unsupported on Windows
- 2026-11-29 — D14 Message bus is NATS JetStream instead of Redis Streams — no official Windows Redis; NATS has a native binary and is the plan's listed alternative
- 2026-11-29 — D13 Tool sandbox (Docker + gVisor, Firecracker) is deferred to the Phase 3 dedicated box; no weaker Windows substitute — gVisor/Firecracker are Linux-only and Windows Sandbox can't enforce an egress allowlist
- 2026-11-29 — D12 Distributed inference: multiple GPUs in one box split via llama.cpp; multi-node (vLLM + Ray) deferred to the Phase 3 dedicated box — vLLM is Linux-only, Ray on Windows is beta
- 2026-11-29 — D11 Main LLM serving stays on llama.cpp, confirming D2 under D10 — vLLM is Linux-only
- 2026-11-29 — D10: Core runs Windows-native, no WSL; data in D:\jarvis-data — owner's choice
- 2026-11-29 — D9 Audio fixtures stay out of git in ~/jarvis-data/fixtures, fetched or recorded by script; only synthetic clips under 100 KB allowed in evals/fixtures/ — no audio in the repo
- 2026-11-29 — D8 Ubuntu 24.04 in WSL2 with its virtual disk on D: (C: has 115 GB free); venv at ~/.venvs/jarvis via UV_PROJECT_ENVIRONMENT — space for weights and ~/jarvis-data; Windows and WSL can't share a venv
- 2026-11-29 — D7 CI runs on ubuntu-latest — matches the Core's OS (WSL2 Ubuntu)
- 2026-11-29 — D6 Pyright strict for core/, policy/, gateway/, memory/; standard elsewhere — per code standards
- 2026-11-29 — D5 Interfaces are typing.Protocol in core/interfaces/; hot-path audio types are frozen dataclasses, messages are pydantic v2 — swappable vendors, no validation overhead per audio frame
- 2026-11-29 — D4 Repo is D:\jarvis_dev\jarvis_rework (GitHub: jarvis_rework); docs copied from D:\jarvis\docs — existing git remote
- 2026-11-29 — D3 TTS (Kokoro), VAD (Silero) and wake word (openWakeWord) run on CPU — keep VRAM for fast LLM + STT
- 2026-11-29 — D2 Model server is llama.cpp (OpenAI-compatible); vLLM dropped for now — impractical on 6 GB Turing
- 2026-11-29 — D1 GPU is an RTX 2060 6 GB (not ≤16 GB as assumed): fast model + STT on GPU, main model as RAM-offloaded MoE, cloud consultant for hard tasks; Phase 1 features and 800 ms gate unchanged; if fast model + STT miss 800 ms on the 2060, the 24 GB GPU upgrade moves forward (logged then) — measured hardware
- 2026-11-29 — Plan v1.0 locked — scope, phases and gates fixed; see docs/PLAN.md
- 2026-11-29 — Core runs on current PC in WSL2; GPU ≤16 GB → 14B-class main + 3–4B fast model; cloud consultant for hard tasks — hardware on hand
- 2026-11-29 — iPhone → native Swift app via TestFlight — required by Meta Wearables Device Access Toolkit
- 2026-11-29 — Smart home starts fresh with Home Assistant + Zigbee + Matter (Phase 4) — no existing gear
- 2026-11-29 — Designed butler voice, not a clone of a real person — rights

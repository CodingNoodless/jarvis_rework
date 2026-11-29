# Decision log

One line per change to the locked plan or per major technical choice. Newest first.
Format: `YYYY-MM-DD — what changed — why`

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

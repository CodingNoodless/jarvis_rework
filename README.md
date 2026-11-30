# jarvis_rework

Local-first, always-on personal assistant. One agent on a home server ("the Core"), reachable from every device.

Plan: `docs/PLAN.md` · Decisions: `docs/DECISIONS.md` · Backlog: `docs/BACKLOG.md`

## Setup

The Core runs natively on Windows (no WSL). Heavy data lives in `JARVIS_DATA_DIR`
(default `D:\jarvis-data`), never in the repo.

```powershell
uv sync                          # install
copy .env.example .env
.\scripts\setup_llamacpp.ps1     # pinned llama.cpp CUDA build into $JARVIS_DATA_DIR\bin
```

## Commands

```bash
uv run ruff check . --fix && uv run ruff format .   # lint + format
uv run pyright                                      # typecheck
uv run pytest -q                                    # tests
uv run python -m scripts.bench run --smoke          # benchmark harness self-test (~5 min)
uv run python -m scripts.bench run                  # full model benchmark
uv run python -m scripts.bench.record_clips         # record STT clips (--list-devices, --device, --tag)
uv run python -m scripts.bench stt                # rerun STT only on all recorded clips (glasses-hfp)
uv run python -m scripts.bench tools <model ids>  # rerun tool calling + refusals only
```

## Layout

| Dir | Purpose |
| --- | --- |
| `core/` | orchestrator, router, persona loading; `core/interfaces/` holds the swappable model/service protocols |
| `gateway/` | single device endpoint (WebSocket + WebRTC) |
| `voice/` | wake word, VAD, STT, TTS, audio I/O, barge-in |
| `tools/` | tool implementations |
| `policy/` | dispatcher → policy engine, audit log, kill switch |
| `memory/` | Phase 2 |
| `skills/` | Phase 3 |
| `edge/` | Phase 4 |
| `evals/` | eval suite, benchmarks, refusal set |
| `persona/` | `persona.md` |
| `scripts/` | setup, benchmarks, maintenance |
| `ios/`, `ui/`, `devices/` | Swift app, desktop HUD, device firmware |

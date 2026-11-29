# jarvis_rework

Local-first, always-on personal assistant. One agent on a home server ("the Core"), reachable from every device.

Plan: `docs/PLAN.md` · Decisions: `docs/DECISIONS.md` · Backlog: `docs/BACKLOG.md`

## Setup

```bash
uv sync                      # install (Windows: .venv in repo)
cp .env.example .env
```

In WSL, keep the venv off the Windows filesystem:

```bash
export UV_PROJECT_ENVIRONMENT=~/.venvs/jarvis
uv sync
```

## Commands

```bash
uv run ruff check . --fix && uv run ruff format .   # lint + format
uv run pyright                                      # typecheck
uv run pytest -q                                    # tests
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

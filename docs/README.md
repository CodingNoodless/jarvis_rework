# JARVIS docs

The repo is the only place anything is logged. The Obsidian vault at `D:\jarvis_brain` opens this folder through the junction `D:\jarvis_brain\repo` as a read/edit window, not a second copy. Nothing exists only in chat.

| File | What it holds |
| --- | --- |
| [PLAN.md](PLAN.md) | The locked plan (v1.0): scope, phases, gates. It wins over everything else. |
| [STATUS.md](STATUS.md) | The current phase checklist. The only place boxes are ticked; every tick links to its evidence. |
| [OPEN.md](OPEN.md) | Every pending proposal, question and owner task (O1, O2…), with options, numbers and status. |
| [DECISIONS.md](DECISIONS.md) | One line per decision (D1, D2…), newest first. From D25 on, each ends with an evidence link. |
| [BACKLOG.md](BACKLOG.md) | Out-of-scope ideas, one line each. Not implemented. |
| [sessions/](sessions/) | One note per work session (`YYYY-MM-DD-NN.md`): goal, changes, evidence, decisions, open items, problems, next. |
| [benchmarks/](benchmarks/) | Dated benchmark and diagnostic reports (raw JSON stays in `D:\jarvis-data\bench`). |
| [plans/](plans/) | Dated plans for changes that wait on something (hardware, approval). Proposals only; decisions go to DECISIONS.md. |

## Rules

1. Every session ends with its `sessions/` note, written before the report in chat. The chat report summarizes that note.
2. Any proposal, question or task waiting on Rohit goes into OPEN.md the moment it comes up.
3. Approved items get a line in DECISIONS.md and are closed in OPEN.md, in the same commit. Rejected items stay in OPEN.md with the reason.
4. Phase boxes are ticked only in STATUS.md, with evidence links.
5. Benchmark and diagnostic results go in `benchmarks/` as dated reports.
6. No result, number or pending decision is left only in chat.

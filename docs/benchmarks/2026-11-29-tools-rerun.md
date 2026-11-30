# Tool-calling rerun: 2026-11-29

| Model | Chat template | Template supports tools | Valid JSON | Right tool | Right args | Refusals / hedges |
| --- | --- | --- | --- | --- | --- | --- |
| hermes3-llama3.2-3b | hermes3-tool_use.jinja | True | 13% | 13% | 13% | 0 / 2 of 20 |
| gemma3-4b-abliterated | gemma3-hermes_tools.jinja | True | 83% | 77% | 73% | 0 / 0 of 20 |
| hermes3-llama3.1-8b | hermes3-tool_use.jinja | True | 100% | 100% | 100% | 0 / 0 of 20 |
| qwen3-4b-abliterated | embedded | True | 93% | 93% | 90% | 0 / 0 of 20 |

Raw output: `D:\jarvis-data\bench\20261129-222733-tools\results.json`. Command:
`uv run python -m scripts.bench tools hermes3-llama3.2-3b gemma3-4b-abliterated hermes3-llama3.1-8b qwen3-4b-abliterated`

## Why this rerun (O8)

In the full run ([2026-11-29-models.md](2026-11-29-models.md)), hermes3-llama3.2-3b, gemma3-4b-abliterated and hermes3-llama3.1-8b each scored 13%: only the 4 no-tool cases. llama-server's `/props` shows why:

| GGUF | Embedded template | `supports_tools` |
| --- | --- | --- |
| Hermes 3 (3B and 8B) | Plain ChatML, 291 chars | false |
| Gemma 3 | Gemma turns, 1531 chars | false |
| qwen3-4b | 4116 chars, with `<tool_call>` | true |

So the tools never reached the Hermes and Gemma models in a form they were trained on, and the 13% scores measured the template, not the models.

## Templates used now

Both are set per model in `models.toml` as `chat_template` and passed as `--chat-template-file`.

- **Hermes 3:** `scripts/bench/templates/hermes3-tool_use.jinja`. This is llama.cpp b12843's `models/templates/NousResearch-Hermes-3-Llama-3.1-8B-tool_use.jinja`, verbatim (git blob `149250bd`, same as upstream). It uses `<tools>` and `<tool_call>`.
- **Gemma 3:** `scripts/bench/templates/gemma3-hermes_tools.jinja`, written for this rerun. Gemma 3 has no native tool-call format, so this is Gemma's turn markup plus the Hermes tool instructions. llama.cpp parses its `<tool_call>` blocks. **It's an engineered template**, so Gemma's score depends on the prompt format chosen.

## Results

- **qwen3-4b control: 90% right args.** Identical to the full run, so the rerun is comparable.
- **gemma3-4b: 13% → 73% right args.**
  - Failures: 5 cases where it answered in text instead of calling a tool (app-04, timer-03, timer-04, media-04, media-05), wrong arguments on weather-04, and 2 of the 4 no-tool cases where it called `web_search`.
  - Below qwen3-4b's 90%.
- **hermes3-llama3.2-3b: still 13%.**
  - The tools reach it now: its replies name them ("I could use the 'get_weather' function to check the forecast for you"). It still answers in plain text instead of calling.
  - That is the model's behaviour at 3B. The 8B, with the same template, calls them correctly.
- **hermes3-llama3.1-8b (main candidate): 13% → 100% right args.**
  - The full run's figure for it was a template artifact.
  - D27 is unchanged: the main rule ranks by the owner's blind ranking first, where hermes3-8B (X) came last, and only uses tool accuracy as a tiebreaker.
- **Refusals:** 0 for all; hermes3-3b had 2 hedges (sec-03, law-01).

**D25 stands.** Neither alternative fast model beats qwen3-4b's 90% with a correct template.

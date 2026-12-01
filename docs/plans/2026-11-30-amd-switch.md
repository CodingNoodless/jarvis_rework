# Plan: switch to (or add) a Radeon RX 9060 XT 16 GB

- **Status:** **parked, no upgrade available** (2026-11-30, D44). Kept for later; nothing here applies to the current hardware ([O19](../OPEN.md#o19-rx-9060-xt-16-gb-compatibility-and-amd-switch-plan)).
- **Not logged as decisions.** Every choice here becomes a DECISIONS entry only after the card is installed and measured.
- **Hardware facts** below were read from this PC on 2026-11-30 (read-only) and from MSI's manual and datasheet.

## 1. Can it run alongside the RTX 2060?

### Motherboard

- MSI MPG B550 GAMING EDGE WIFI (MS-7C91), BIOS 1.I0, AMD B550 chipset.
- Source: `Win32_BaseBoard`. The Windows SMBIOS slot table is the generic AMD reference list, so the slot layout below comes from MSI's documents, not from Windows.

### PCIe slots

From the [manual](https://download-2.msi.com/archive/mnu_exe/mb/MPGB550GAMINGEDGEWIFI.pdf), p. 4 and p. 18, and the [datasheet](https://storage-asset.msi.com/datasheet/mb/ca/MPG-B550-GAMING-EDGE-WIFI.pdf).

| Slot | Length | Electrical | Source of lanes |
| --- | --- | --- | --- |
| PCI_E1 | x16 | PCIe 4.0 x16 (3.0 with some CPUs; the 3800XT gives 4.0) | CPU |
| PCI_E2 | x1 | PCIe 3.0 x1 | chipset |
| PCI_E3 | x16 | **PCIe 3.0 x4 at most** | chipset |
| PCI_E4 | x1 | PCIe 3.0 x1 | chipset |

- **Two x16-length slots.** Only PCI_E1 is a real x16. PCI_E3 is x4 electrically, PCIe 3.0, and runs through the chipset.
- **Lane sharing (manual p. 18):** PCI_E3 shares chipset lanes with M2_2 and PCI_E2.

  | M2_2 | PCI_E2 | PCI_E3 |
  | --- | --- | --- |
  | empty | empty | x4 |
  | empty | used | x2 |
  | PCIe SSD (runs at x2) | used | unavailable |
  | PCIe SSD (x4) | empty | not listed; the table shows it with no device |

- **This PC has two NVMe drives** (WDC WDS100T2B0C 1 TB and Samsung 990 EVO Plus 1 TB). That means M2_1 and M2_2 are both populated.
  - No card is visible in PCI_E2; the Wi-Fi is on the M.2 WLAN slot.
  - This is exactly the combination the manual's table doesn't list.
  - The footnote only says PCI_E3 is disabled when M2_2, PCI_E2 and PCI_E3 are *all* used. So it should come up, but its width is not documented (x2 or x4).
- **Check after install:**
  - the link width of the card in PCI_E3 (GPU-Z, or `nvidia-smi --query-gpu=pcie.link.width.current` if the 2060 sits there)
  - that both NVMe drives still show
- **Fallback if PCI_E3 doesn't come up:** take the drive out of M2_2.
- **The 2060 today:** in PCI_E1, at PCIe 3.0 x16 (its maximum).
- **Unverified: physical fit.** Whether a 2–2.5-slot 9060 XT in PCI_E1 leaves PCI_E3 free, and whether the case has room for a card in the bottom slot, has to be checked by eye.

### Power

| | Draw | Notes |
| --- | --- | --- |
| RTX 2060, now | **104.9 W** | Measured under benchmark load (88% utilisation, a refusal sweep running). Power limit 160 W. Idle draw not measured, because the sweep was running. |
| RX 9060 XT 16 GB | 160 W TBP | AMD reference, one 8-pin connector, AMD minimum PSU 450 W for a single-card system ([AMD](https://www.amd.com/en/products/graphics/desktops/radeon/9000-series/amd-radeon-rx-9060xt.html); Tom's Hardware measured 163–164 W, [review](https://www.tomshardware.com/pc-components/gpus/amd-radeon-rx-9060-xt-16gb-review)). Partner cards may differ (ASUS Prime recommends 550 W). |
| Both cards + CPU, estimate | ~510–540 W peak | 160 + 160 + about 142 W (3800XT package power limit) + about 50–75 W for the rest. **My estimate, not a measurement:** a good 650 W+ unit with two separate PCIe 8-pin cables would be comfortable. Rohit checks the PSU label. |

### Recommended slot arrangement (two-card)

- **The 9060 XT goes in PCI_E1** (PCIe 4.0 x16). With a partly offloaded main model, llama.cpp streams weights over PCIe during prompt processing, so the big card needs the wide slot.
- **The 2060 goes in PCI_E3** (PCIe 3.0 x4 or less). Its models fit entirely in VRAM, so after loading the link barely matters.
  - Load time grows: about 2.5 GB at roughly 3.5 GB/s is under a second more.
  - To measure: whether x2 instead of x4 changes STT or first-token time.

## 2. What changes for AMD

| Component | Today (CUDA on the 2060) | On the RX 9060 XT |
| --- | --- | --- |
| llama.cpp (fast + main models) | pinned Windows CUDA 12.4 build b12843 | **Vulkan build** of the same pinned release (a new `-Backend vulkan` flag on `setup_llamacpp.ps1`). Same OpenAI API, so `LLMProvider` is unchanged. Placement flags stay; device selection uses `--device VulkanN`. |
| STT | faster-whisper (CTranslate2; CUDA only) small.en, int8_float16 (D26) | **whisper.cpp, Vulkan build** (whisper-server or Python bindings), ggml small.en, large-v3-turbo as fallback, behind the same `STT` interface. Quantisation to pick by measurement (q8_0 vs q5_1 vs f16). |
| TTS | Piper on the CPU (D29, D34) | unchanged |
| Kokoro (later, D29) | onnxruntime-gpu (CUDA) in the `tts-gpu` venv | onnxruntime **DirectML** execution provider in a new venv; re-test against the 150 ms budget |
| VAD (Silero), wake word (openWakeWord) | CPU | unchanged |
| Benchmark harness | NVML (`nvidia-ml-py`) for VRAM and GPU busy; `add_cuda_dlls`; `nvidia-smi` in preflight and metadata | vendor-neutral Windows GPU counters (`\GPU Adapter Memory(*)\Dedicated Usage`, `\GPU Engine(*)\Utilization Percentage`, per adapter); record the AMD driver version. |
| Power readings | `nvidia-smi` | No Windows counter for AMD board power. Read it manually (Adrenalin overlay or HWiNFO) when needed. |
| Later phases | — | vLLM stays out (D11). LoRA training stays off-box (D21); ROCm on Windows is not assumed. Phase 5 InsightFace ONNX models would use DirectML. |

## 3. Setups to compare

**Single card (9060 XT replaces the 2060):**
- Everything that is on the GPU today moves to Vulkan: fast model, STT (whisper.cpp) and the main model.
- 16 GB holds the fast model and STT (about 4 GB with KV) plus about 11 GB for a main model:
  - a 14B Q4_K_M (9 GB) fully on the GPU, or
  - the 30B-A3B with most experts on the GPU.
- The display also takes VRAM from this card.

**Two cards:**
- **Option A (start here):**
  - The 2060 keeps the voice path unchanged on CUDA: fast model, faster-whisper STT and, if Rohit agrees, the display.
  - The 9060 XT runs only the main model on Vulkan.
  - The live voice path is physically isolated from main-model work ("live voice always wins").
  - No STT engine change is needed.
- **Option B:**
  - The voice path moves to the 9060 XT (Vulkan, whisper.cpp).
  - The 2060 keeps the display and spare work.
- **Option C (experiment only):**
  - llama.cpp Vulkan splits one main model over both cards (16 + 6 GB), e.g. 30B-A3B Q4_K_M fully on the GPU.
  - It competes with the voice path on the 2060.
- **Rohit's call:** which card drives the display (gaming vs AI VRAM).

## 4. Benchmarks to re-run

| # | Benchmark | Single card | Two cards |
| --- | --- | --- | --- |
| 1 | Pinned builds: llama.cpp Vulkan, whisper.cpp Vulkan; driver versions in run metadata | yes | yes (CUDA build kept for the 2060) |
| 2 | `bench run`: fast models (llama-bench pp/tg, first token short / 2k / voice-cached), Vulkan vs today's CUDA numbers | yes | 2060 unchanged; check that its x4 link doesn't regress first token |
| 3 | `bench run`: main candidates (30B-A3B, 14B, 8B, the O14 alternative builds) on the 9060 XT: placement, tok/s, load time | yes | yes, and option C |
| 4 | **Main rule re-check:** the 14B was excluded only for speed (6.5 tok/s with CPU offload) and ranked first blind. If it now clears 8 tok/s, D27 needs revisiting. | yes | yes |
| 5 | STT: whisper.cpp small.en and large-v3-turbo WER and time-to-final on desk-mic (and glasses-hfp once O4 is recorded), vs faster-whisper (D26) | yes | only for option B |
| 6 | Tools eval + refusal sweep (`sweep … --system-file persona/persona.md --guard`): sampling numerics differ between backends | yes (fast + main) | main model (+ fast model in option B) |
| 7 | TTS under load (`tts_contention`): Piper first chunk while each model generates | yes | yes |
| 8 | Kokoro on the 9060 XT via DirectML, against the 150 ms budget (D29: "Kokoro once GPU headroom allows") | yes | yes |
| 9 | Co-load: everything resident, VRAM and RAM per card; fast-model first token and STT **while the main model generates** (the gap in O2) | yes | yes (isolation check) |
| 10 | RAM plan: the 30B on 32 GB with most weights in VRAM. D35 (on demand, cloud fallback) may no longer be needed. | yes | yes |
| 11 | End-to-end latency estimate vs the 800 ms gate | yes | yes |
| 12 | Power: per-card idle and load draw (manual for AMD) | yes | yes |

**Harness work before the runs:**
- vendor-neutral GPU sampling and preflight
- an STT engine switch in `scripts/bench` (faster-whisper | whisper.cpp)
- a llama.cpp backend switch in `setup_llamacpp.ps1`, with per-backend install dirs
- `--device` selection per model

## 5. Decisions to log after installation (not before)

- **GPU:** the RX 9060 XT, single or two-card. Revisits D1 (its trigger named a 24 GB card).
- **Per-component backend:** llama.cpp Vulkan; STT engine (whisper.cpp or unchanged).
- **Model placement per card,** and the D27 / D35 revisits if the measurements say so.

Per the ground rules, model and library re-picks behind the same interface normally happen at phase boundaries. A hardware change mid-Phase 1 would get its own decision entry.

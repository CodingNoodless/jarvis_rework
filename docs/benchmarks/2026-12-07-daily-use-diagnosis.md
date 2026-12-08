# Daily-use diagnosis, 2026-12-07

Why JARVIS wasn't working on Dec 6 and 7: two separate faults. Sources: `<data_dir>/logs/launcher-20261207.log`, `voice-2026120{2,3,4,6,7}.jsonl`, `<data_dir>/reports/daily-2026-12-0{6,7}.md`, and direct PortAudio probes.

## 1. Crash loop on the EarPods output (fixed)

- **What happened:** at 16:12 the wired USB-C EarPods (Apple VID 05AC) appeared. The launcher switched to the `rode + earpods` profile, and the voice loop exited with `PortAudioError: Invalid device [-9996]` while opening the output, **28 times** between 16:12 and 17:05. JARVIS was deaf the whole time.
- **Cause:** the EarPods *output* endpoint is held exclusively by another app. Every host API fails on it: WASAPI `-9996`, MME "Device unavailable" `-9985`, DirectSound `0x8889000A` = `AUDCLNT_E_DEVICE_IN_USE`. The EarPods *input*, the RODE in and out, and the Realtek out all open fine.
- **The likely holder:** Voicemeeter (running since login, 16:02). Zoom started at 16:14, after the first failure.
- **The JARVIS fault:** `profiles.connected()` checks that a device is *listed*, not that it *opens*, and the supervisor retried the same profile forever.
- **Fix** (`5014505`, merged, shipped to jarvis-live): a profile whose loop exits twice in a row before leaving `starting` is benched, and the next connected profile runs at once. The bench clears on a device change or a tray Restart. A lone failing profile is still retried with backoff. There are 5 regression tests.
- **Checks:** ruff clean; pyright 0 errors; pytest 522 passed.

## 2. Desk mic (RODE NT-USB) barely triggers JARVIS (open, O57)

| Days | Path | Wakes | Median wake score | Wake → speech heard |
| --- | --- | --- | --- | --- |
| Dec 2–4 | glasses / bench audio | 52 | 0.93–0.98 | 52 of 52 |
| Dec 6–7 | RODE desk mic | 22 | 0.37–0.42 | 6 of 22 |

- **Pattern:** a wake fires just over the 0.3 threshold, JARVIS listens, the VAD (0.5) hears no speech for 8 s, and the loop goes back to idle. Dec 6: 0 transcripts, 0 replies. Dec 7: 0.
- **Not a regression:** the RODE path was never live-tested; the O44 live run used the glasses.
- **Ambient RODE level now:** noise floor −90 dBFS (quietest 20% of 20 ms frames). That is unusually quiet for a condenser mic, which points to low gain (RODE Central or the Windows input level). Unconfirmed until it's measured with speech.
- **Next:** a 10-second mic check with the owner speaking. It reports the speech level, the wake score and VAD frames through JARVIS's own models. If the gain is low, raise it and recheck. If the level is fine and the scores are still low, look at the resampling and channel path.

## Effect on the exit gate

The daily-use week (D61/D62) has banked **0 usable days**: Dec 5 has no logs, and Dec 6 and 7 have 0 completed turns. It restarts once O57 is fixed.

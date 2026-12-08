# Phone STT: is the browser resampler the cause? (2026-12-07)

**Question:** the owner reports much worse transcription on the iPhone web client than at the PC.

**Tonight's phone transcripts** (`conversation-20261207.jsonl`, device=phone):
- **Short phrases right:** "What's the weather right now?", "What's my name?"
- **Longer ones garbled:** "…check if there are fireworks and sentences? Scuttle this chair for a new…", "…fireworks and Intenrances cause the stare."

**Hypothesis tested:** `gateway/static/worklet.js` resamples 48 kHz → 16 kHz by linear interpolation with no anti-aliasing filter, so 8–24 kHz energy folds into the speech band.

**Method:**
- **Speech:** 16 query sentences, 158 words, from Piper (22.05 kHz, so content up to 11 kHz), upsampled to 48 kHz. Run clean and with white noise at −45 dBFS.
- **Paths:** the real old worklet and a candidate with a 95-tap Blackman-sinc low-pass at 6.8 kHz, both executed in Node through the AudioWorklet API. An ideal reference: scipy `resample_poly`.
- **STT:** faster-whisper small.en on the CPU, int8. The GPU was busy with live JARVIS.

| Condition | Ideal | Old worklet | Filtered worklet |
| --- | --- | --- | --- |
| Clean | 7.0% WER (11/158) | 7.0% | 7.0% |
| −45 dBFS noise | 5.1% (8/158) | 5.1% | 5.1% |

**Result: not the cause.** All three paths give identical word errors. The filter is parked on `fix/phone-resampler-antialias`, unmerged.

**Limits:**
- Synthetic speech has no energy above 11 kHz; a real mic does.
- No real phone audio was available to test: the gateway doesn't keep any.

**Next:** see [O59](../OPEN.md#o59-phone-transcription-is-much-worse-than-at-the-pc).

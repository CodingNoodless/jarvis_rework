"""Record the STT benchmark clips, one prompted command at a time.

Clips go to $JARVIS_DATA_DIR/fixtures/stt/<tag>/<id>.wav (16 kHz mono PCM16), never the repo (D9).
Reference transcripts live in evals/fixtures/stt/manifest.json.

    uv run python -m scripts.bench.record_clips --list-devices
    uv run python -m scripts.bench.record_clips             # 10 desk-mic clips, default input
    uv run python -m scripts.bench.record_clips --device 7 --tag glasses-hfp    # 5 glasses
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

import numpy as np

from scripts.bench.audio import SAMPLE_RATE, Audio, load_manifest, resample, trim_silence, write_wav
from scripts.bench.config import get_paths


def list_devices() -> None:
    import sounddevice as sd

    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            api = sd.query_hostapis(d["hostapi"])["name"]
            print(f"{i:3d}  {d['name']}  [{api}, {int(d['default_samplerate'])} Hz]")


def _record(seconds: float, device: int | None) -> tuple[Audio, int]:
    import sounddevice as sd

    try:
        sr = SAMPLE_RATE
        data: Any = sd.rec(
            int(seconds * sr), samplerate=sr, channels=1, dtype="float32", device=device
        )
    except sd.PortAudioError:
        sr = int(sd.query_devices(device, "input")["default_samplerate"])
        data = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="float32", device=device)
    sd.wait()
    return np.asarray(data[:, 0], dtype=np.float32), sr


def _countdown(n: int = 3) -> None:
    for i in range(n, 0, -1):
        print(f"  {i}...", end=" ", flush=True)
        time.sleep(0.7)
    print("  ● SPEAK NOW", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--device", type=int, default=None, help="input device index (see --list-devices)"
    )
    ap.add_argument("--tag", default="desk-mic", help="clip set to record: desk-mic or glasses-hfp")
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--only", help="comma-separated clip ids to (re)record")
    args = ap.parse_args(argv)

    if args.list_devices:
        list_devices()
        return 0

    clips = [c for c in load_manifest() if c.tag == args.tag]
    if args.only:
        wanted = set(args.only.split(","))
        clips = [c for c in clips if c.id in wanted]
    if not clips:
        print(f"No clips with tag {args.tag!r} in the manifest.", file=sys.stderr)
        return 1

    root = get_paths().stt_clips
    print(f"Recording {len(clips)} clips (tag {args.tag}) to {root / args.tag}")
    print("Speak naturally, as you would to JARVIS.")
    print("After each take: Enter = keep, r = redo, q = quit.\n")
    for n, clip in enumerate(clips, 1):
        seconds = max(3.0, 0.45 * len(clip.text.split()) + 2.0)
        while True:
            print(f'[{n}/{len(clips)}] {clip.id}:  "{clip.text}"')
            input("  Press Enter when ready...")
            _countdown()
            audio, sr = _record(seconds, args.device)
            audio = trim_silence(resample(audio, sr), SAMPLE_RATE)
            peak = float(np.max(np.abs(audio))) if audio.size else 0.0
            note = "  (very quiet: check the input device)" if peak < 0.05 else ""
            print(f"  captured {len(audio) / SAMPLE_RATE:.1f}s, peak {peak:.2f}{note}")
            choice = input("  Enter = keep, r = redo, q = quit: ").strip().lower()
            if choice == "q":
                return 1
            if choice != "r":
                write_wav(clip.path(root), audio)
                break
    print(f"\nDone. {len(clips)} clips in {root / args.tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

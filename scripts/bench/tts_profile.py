"""Break one Kokoro call into stages to find where first-chunk latency goes.

uv run python -m scripts.bench.tts_profile [--reps 10] [--provider CUDAExecutionProvider]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from scripts.bench.config import get_paths, load_config
from scripts.bench.download import fetch_tts
from scripts.bench.metrics import summarize
from scripts.bench.tts_bench import TTS_TEXTS


def _time(fn: Callable[[], Any], reps: int) -> dict[str, float]:
    fn()  # warm-up
    out: list[float] = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t0) * 1000)
    return summarize(out)


def profile(
    reps: int, variant: str, provider: str | None, threads: int | None = None
) -> dict[str, Any]:
    import onnxruntime as rt
    import phonemizer
    from kokoro_onnx import Kokoro
    from kokoro_onnx.trim import trim as trim_audio
    from phonemizer.backend import EspeakBackend

    cfg = load_config()
    files = fetch_tts(get_paths(), cfg)
    model = str(files[variant])
    providers = [provider] if provider else ["CPUExecutionProvider"]
    so = rt.SessionOptions()
    if threads:
        so.intra_op_num_threads = threads
    sess = rt.InferenceSession(model, sess_options=so, providers=providers)
    kokoro = Kokoro.from_session(sess, str(files["voices"]))
    lang, voice_name = cfg.tts.lang, cfg.tts.voice
    text = TTS_TEXTS["ack"]

    out: dict[str, Any] = {
        "variant": variant,
        "providers": sess.get_providers(),
        "threads": threads or "default",
        "text": text,
    }

    # 1. Phonemization the way kokoro-onnx 0.6.1 does it: phonemizer.phonemize() builds a new
    #    EspeakBackend on every call.
    out["phonemize_per_call_backend"] = _time(
        lambda: phonemizer.phonemize(text, lang, preserve_punctuation=True, with_stress=True), reps
    )
    # 2. Same phonemes from one backend created once.
    backend = EspeakBackend(lang, preserve_punctuation=True, with_stress=True)
    out["phonemize_persistent_backend"] = _time(
        lambda: backend.phonemize([text], strip=True)[0], reps
    )
    out["backend_create"] = _time(
        lambda: EspeakBackend(lang, preserve_punctuation=True, with_stress=True), reps
    )

    # 3. Voice style lookup: voices-v1.0.bin is an .npz, read lazily from the zip on each access.
    out["voice_lookup_npz"] = _time(lambda: kokoro.voices[voice_name], reps)

    phonemes = kokoro.tokenizer.phonemize(text, lang)
    tokens = kokoro.tokenizer.tokenize(phonemes)
    style = kokoro._style_for(kokoro.voices[voice_name], len(tokens))  # pyright: ignore[reportPrivateUsage]
    out["tokenize"] = _time(lambda: kokoro.tokenizer.tokenize(phonemes), reps)

    # 4. ONNX inference alone.
    audio_holder: list[np.ndarray] = []

    def infer() -> None:
        audio, _ = kokoro._infer(tokens, style, 1.0)  # pyright: ignore[reportPrivateUsage]
        audio_holder[:] = [audio]

    out["onnx_infer"] = _time(infer, reps)
    out["tokens"] = len(tokens)
    out["audio_s"] = len(audio_holder[0]) / 24000

    # 5. Post-processing (silence trim).
    out["trim"] = _time(lambda: trim_audio(audio_holder[0]), reps)

    # 6. The whole streamed call, as the benchmark measures it, and the event-loop overhead.
    async def first_chunk() -> None:
        stream = kokoro.create_stream(text, voice=voice_name, speed=1.0, lang=lang)
        async for _ in stream:
            await stream.aclose()
            return

    out["create_stream_first_chunk_new_loop"] = _time(lambda: asyncio.run(first_chunk()), reps)
    loop = asyncio.new_event_loop()
    out["create_stream_first_chunk_same_loop"] = _time(
        lambda: loop.run_until_complete(first_chunk()), reps
    )
    loop.close()
    out["asyncio_run_empty"] = _time(lambda: asyncio.run(asyncio.sleep(0)), reps)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--variant", default="kokoro-fp32")
    ap.add_argument("--provider", default=None)
    ap.add_argument("--threads", type=int, default=None, help="onnxruntime intra-op threads")
    args = ap.parse_args(argv)
    res = profile(args.reps, args.variant, args.provider, args.threads)
    print(json.dumps({k: (v["median"] if isinstance(v, dict) and "median" in v else v)
                      for k, v in res.items()}, indent=2))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

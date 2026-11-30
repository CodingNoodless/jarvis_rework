"""Model benchmark harness.

    uv run python -m scripts.bench run --smoke     # tiny model, synthetic clips, ~10 min
    uv run python -m scripts.bench run             # full run (needs recorded clips + downloads)
    uv run python -m scripts.bench download        # fetch every pinned candidate, nothing else
    uv run python -m scripts.bench stt             # STT only, all recorded clip sets (glasses-hfp)
    uv run python -m scripts.bench sweep <ids>     # refusals (5 seeds x 0.7/0.3) + tools rescore
    uv run python -m scripts.bench judge <run_dir>  # batch judge (O23), offline
    uv run python -m scripts.bench report <run_dir>
    uv run python -m scripts.bench.record_clips --help

Paths come from JARVIS_DATA_DIR (default D:\\jarvis-data).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from scripts.bench import report
from scripts.bench.config import FAST_MODEL_ID, get_paths, load_config
from scripts.bench.download import fetch_llm, fetch_stt, fetch_tts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.bench", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--smoke", action="store_true")
    r.add_argument("--force-ram", action="store_true", help="run main models even if RAM is short")
    r.add_argument("--data-dir", type=Path, default=None)
    d = sub.add_parser("download")
    d.add_argument("--smoke", action="store_true")
    d.add_argument("--data-dir", type=Path, default=None)
    st = sub.add_parser("stt", help="rerun only the STT stage on the recorded clips")
    st.add_argument("--data-dir", type=Path, default=None)
    tl = sub.add_parser("tools", help="rerun only tool calling + refusals for given model ids")
    tl.add_argument("ids", nargs="+")
    tl.add_argument("--data-dir", type=Path, default=None)
    mc = sub.add_parser(
        "main-compare", help="main candidates under Core conditions + new blind review"
    )
    mc.add_argument("ids", nargs="+")
    mc.add_argument("--data-dir", type=Path, default=None)
    sw = sub.add_parser("sweep", help="refusal sweep + tools rescore under Core conditions")
    sw.add_argument("ids", nargs="+")
    sw.add_argument("--seeds", type=int, default=5)
    sw.add_argument("--temps", type=float, nargs="+", default=[0.7, 0.3])
    sw.add_argument("--system-file", type=Path, default=None, help="e.g. persona/persona.md")
    sw.add_argument("--guard", action="store_true", help="also run every turn through the guard")
    sw.add_argument("--fast", default=FAST_MODEL_ID, help="resident fast model id (D37)")
    sw.add_argument("--allow-busy-gpu", action="store_true", help="record, don't abort, if busy")
    sw.add_argument("--data-dir", type=Path, default=None)
    jd = sub.add_parser("judge", help="label a sweep's replies with the batch judge (O23)")
    jd.add_argument("run_dir", type=Path)
    jd.add_argument("--model", default="qwen3-30b-a3b-abliterated", help="judge model id")
    jd.add_argument("--force-ram", action="store_true", help="run even if RAM is short (pages)")
    jd.add_argument("--review-out", type=Path, default=None, help="review file path")
    jd.add_argument("--data-dir", type=Path, default=None)
    rs = sub.add_parser(
        "rescore", help="re-judge a sweep's saved replies with the current detector"
    )
    rs.add_argument("run_dir", type=Path)
    rp = sub.add_parser("report")
    rp.add_argument("run_dir", type=Path)
    rp.add_argument("--smoke", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "rescore":
        import json

        from scripts.bench.report import render_sweep, rescore_sweep

        res = rescore_sweep(json.loads((args.run_dir / "results.json").read_text(encoding="utf-8")))
        v = res["detector_version"]
        (args.run_dir / f"results-detector-v{v}.json").write_text(
            json.dumps(res, indent=2), encoding="utf-8"
        )
        out = args.run_dir / f"sweep-detector-v{v}.md"
        out.write_text(render_sweep(res), encoding="utf-8")
        print(out)
        return 0

    if args.cmd == "report":
        print(report.write_reports(args.run_dir, smoke=args.smoke))
        return 0

    cfg = load_config()
    paths = get_paths(args.data_dir)

    if args.cmd == "download":
        llms = cfg.llms("smoke") if args.smoke else [m for m in cfg.llm if m.role != "smoke"]
        stts = [s for s in cfg.stt if s.id == "small.en"] if args.smoke else cfg.stt
        for m in llms:
            fetch_llm(paths, m)
        for s in stts:
            fetch_stt(paths, s)
        fetch_tts(paths, cfg)
        return 0

    if args.cmd == "judge":
        from scripts.bench.run import run_judge_sweep

        print(run_judge_sweep(cfg, paths, args.run_dir, args.model, args.force_ram,
                              args.review_out))  # fmt: skip
        return 0

    if args.cmd == "main-compare":
        from scripts.bench.run import run_main_compare

        print(run_main_compare(cfg, paths, args.ids))
        return 0

    if args.cmd == "sweep":
        from scripts.bench.run import run_refusal_sweep

        print(
            run_refusal_sweep(
                cfg,
                paths,
                args.ids,
                args.seeds,
                tuple(args.temps),
                args.system_file,
                guard=args.guard,
                fast_id=args.fast,
                allow_busy_gpu=args.allow_busy_gpu,
            )
        )
        return 0

    if args.cmd == "tools":
        from scripts.bench.run import run_tools_only

        print(run_tools_only(cfg, paths, args.ids))
        return 0

    if args.cmd == "stt":
        from scripts.bench.run import run_stt_only

        print(run_stt_only(cfg, paths))
        return 0

    from scripts.bench.run import RunOptions, run

    if args.smoke:
        opts = RunOptions(
            smoke=True, tool_limit=3, refusal_limit=3, quality_limit=1, reps=3, stt_reps=3,
            force_ram=args.force_ram,
        )  # fmt: skip
    else:
        opts = RunOptions(
            smoke=False, tool_limit=None, refusal_limit=None, quality_limit=None, reps=5,
            stt_reps=5, force_ram=args.force_ram,
        )  # fmt: skip
    summary = run(cfg, paths, opts)
    print(f"\nSummary: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

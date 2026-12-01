#!/usr/bin/env bash
# Rented-GPU session 1 (O30, D43, D44): runs ON the pod (Linux, 1x RTX 4090 24 GB), from the
# uploaded repo bundle. Every job writes a done-marker, so a rerun resumes after the last one.
#
#   bash scripts/train/pod_run.sh /workspace/out   [TOTAL_PROMPTS (default 4000)]
#
# Order (models are loaded once each where possible; the 30B reruns ride on loads that happen
# anyway and are the first thing dropped when time runs short):
#   setup -> [judge 30B] O27 judge of the 3 local sweeps, D41 30B rerun (if time)
#         -> [generator 30B] prompts, replies, alternative-30B rerun (if time)
#         -> [judge 30B] filter, judge both 30B reruns -> train -> convert -> pack
# Nothing here reads a key or personal data. evals/hidden is not in the bundle.
set -euo pipefail

OUT=${1:?usage: pod_run.sh OUT_DIR [TOTAL_PROMPTS]}
TOTAL=${2:-4000}
SESSION_LIMIT_MIN=240          # owner's limit: 4 h
RERUN1_LATEST_MIN=70           # start the D27 30B rerun only before this
RERUN2_LATEST_MIN=150          # start the alternative 30B rerun only before this
TRAIN_FULL_LATEST_MIN=165      # 3 epochs only if training starts before this, else 2
GGUF_IDS="qwen3-30b-a3b-abliterated huihui-qwen3-30b-a3b-instruct-2507-abliterated"
# shellcheck source=pod_lib.sh
source "$(dirname "$0")/pod_lib.sh"
J30=$(gguf qwen3-30b-a3b-abliterated)
G30=$(gguf huihui-qwen3-30b-a3b-instruct-2507-abliterated)


# ---------------------------------------------------------------- judge 30B (D27 / D40)
if ! done_ judge-o27 || ! done_ rerun-d27; then
  serve "$J30" judge-30b
  if ! done_ judge-o27; then
    for run in "$REPO"/upload/sweeps/*/; do
      py -m scripts.train.pod_session judge "$run" --url $URL --model-id qwen3-30b-a3b-abliterated
      mkdir -p "$OUT/o27/$(basename "$run")" && cp "$run/judge.json" "$OUT/o27/$(basename "$run")/"
    done
    mark judge-o27
  fi
  if ! done_ rerun-d27; then
    if [ "$(elapsed)" -lt $RERUN1_LATEST_MIN ]; then
      py -m scripts.train.pod_session sweep "$OUT/rerun/qwen3-30b-a3b-abliterated" --url $URL \
        --model-id qwen3-30b-a3b-abliterated
    else
      log "SKIPPED: D27 30B rerun (over $RERUN1_LATEST_MIN min)"
    fi
    mark rerun-d27
  fi
fi

# ---------------------------------------------------------------- generator 30B
if ! done_ prompts || ! done_ replies || ! done_ rerun-alt; then
  serve "$G30" gen-30b
  if ! done_ prompts; then
    py -m scripts.train.gen_prompts "$OUT/data/prompts.jsonl" --url $URL --total "$TOTAL"
    mark prompts
  fi
  if ! done_ replies; then
    py -m scripts.train.gen_replies "$OUT/data/prompts.jsonl" "$OUT/data/raw.jsonl" --url $URL \
      --workers $NP
    mark replies
  fi
  if ! done_ rerun-alt; then
    if [ "$(elapsed)" -lt $RERUN2_LATEST_MIN ]; then
      py -m scripts.train.pod_session sweep "$OUT/rerun/huihui-qwen3-30b-a3b-instruct-2507-abliterated" \
        --url $URL --model-id huihui-qwen3-30b-a3b-instruct-2507-abliterated
    else
      log "SKIPPED: alternative 30B rerun (over $RERUN2_LATEST_MIN min)"
    fi
    mark rerun-alt
  fi
fi

# ---------------------------------------------------------------- judge 30B again
if ! done_ filter || ! done_ judge-reruns; then
  serve "$J30" judge-30b
  if ! done_ filter; then
    py -m scripts.train.filter "$OUT/data/raw.jsonl" "$OUT/data" --url $URL --workers $NP
    mark filter
  fi
  if ! done_ judge-reruns; then
    for run in "$OUT"/rerun/*/; do
      if [ -f "$run/results.json" ]; then  # an if, not &&: a failed judge must stop the run
        py -m scripts.train.pod_session judge "$run" --url $URL --model-id qwen3-30b-a3b-abliterated
      fi
    done
    mark judge-reruns
  fi
fi
stop_server

# ---------------------------------------------------------------- train + convert
if ! done_ train; then
  epochs=3
  [ "$(elapsed)" -ge $TRAIN_FULL_LATEST_MIN ] && { epochs=2; log "2 epochs (late start)"; }
  tpy scripts/train/train_lora.py --data "$OUT/data/train.jsonl" --out "$OUT/adapter" \
    --base "$MODELS/base-4b" --seq 2048 --epochs $epochs | tee "$OUT/train.log"
  mark train
fi
if ! done_ convert; then
  JARVIS_DATA_DIR=$WORK tpy scripts/train/convert_adapter.py "$OUT/adapter" "$OUT/adapter.gguf" \
    --base "$MODELS/base-4b"
  mark convert
fi

# ---------------------------------------------------------------- pack
cp "$PINS" "$OUT/"
tar -czf "$WORK/session1-out.tgz" -C "$OUT" .
sha256sum "$WORK/session1-out.tgz" | tee "$OUT/../session1-out.sha256"
log "finished in $(elapsed) min (limit $SESSION_LIMIT_MIN): download $WORK/session1-out.tgz, then terminate the pod"

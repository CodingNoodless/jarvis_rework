#!/usr/bin/env bash
# Rented-GPU session 2, re-planned for D49 (hybrid judge): runs ON the pod (1x RTX 4090 24 GB)
# from the uploaded bundle. Done-markers make every job resumable.
#
#   bash scripts/train/pod_run2.sh /workspace/out
#
# Uploads expected under upload/ (pack_bundle --add):
#   data/raw-v1.jsonl     session 1's 4,000 generated examples (re-filtered)
#   plan-v2.json          the data v2 prompt plan
#   filter-judge.txt      "split" (the split judge passed acceptance at home) or "none" (the D49
#                         fallback: deterministic checks only, plus the owner's spot-checks)
#   exclude-ids.txt       optional: example ids the owner rejected
#
# Calibration and judge acceptance happen at home before renting (D49). Claude scoring of the
# eval sweep also happens at home: the consultant key never goes to the pod.
#
# Order: setup -> [2507 30B: generator + split judge]
#          2507 blind answers -> data v2 prompts + replies (with the D50 time block)
#          -> filter v1 + v2 raw
#        -> [D27 30B] blind answers -> train adapter v2 -> convert
#        -> [fast 4B + adapter v2] the persona v0.4 + guard sweep -> pack
set -euo pipefail

OUT=${1:?usage: pod_run2.sh OUT_DIR}
SESSION_LIMIT_MIN=180          # this session's ceiling: 3 h
TRAIN_FULL_LATEST_MIN=110      # 3 epochs only if training starts before this, else 2
JUDGE_ID=huihui-qwen3-30b-a3b-instruct-2507-abliterated
D27_ID=qwen3-30b-a3b-abliterated
FAST_ID=huihui-qwen3-4b-instruct-2507-abliterated
GGUF_IDS="$JUDGE_ID $D27_ID $FAST_ID"
# shellcheck source=pod_lib.sh
source "$(dirname "$0")/pod_lib.sh"
UP=$REPO/upload
J=$(gguf $JUDGE_ID)

FJ=$(tr -d ' \r\n' < "$UP/filter-judge.txt")
case "$FJ" in split|none) ;; *) log "STOP: upload/filter-judge.txt must say split or none"; exit 5;; esac

# ---------------------------------------------------------------- 2507 30B: generator + split judge
if ! done_ blind-2507 || ! done_ prompts-v2 || ! done_ replies-v2 || ! done_ filter-v2; then
  serve "$J" judge-2507
  if ! done_ blind-2507; then
    py -m scripts.train.pod_session quality "$OUT/blind/$JUDGE_ID" --url $URL --model-id $JUDGE_ID
    mark blind-2507
  fi
  if ! done_ prompts-v2; then
    py -m scripts.train.gen_prompts "$OUT/data/prompts-v2.jsonl" --url $URL --total 0 \
      --plan "$UP/plan-v2.json" --id-prefix v2-
    mark prompts-v2
  fi
  if ! done_ replies-v2; then
    py -m scripts.train.gen_replies "$OUT/data/prompts-v2.jsonl" "$OUT/data/raw-v2.jsonl" \
      --url $URL --workers $NP
    mark replies-v2
  fi
  if ! done_ filter-v2; then
    cat "$UP/data/raw-v1.jsonl" "$OUT/data/raw-v2.jsonl" > "$OUT/data/raw-all.jsonl"
    excl=()
    [ -f "$UP/exclude-ids.txt" ] && excl=(--exclude-ids "$UP/exclude-ids.txt")
    log "filter judge: $FJ (D49)"
    py -m scripts.train.filter "$OUT/data/raw-all.jsonl" "$OUT/data" --url $URL --workers $NP \
      --judge "$FJ" "${excl[@]}"
    log "filter: $(cat "$OUT/data/filter-stats.json" | tr -d '\n ' | cut -c1-300)"
    mark filter-v2
  fi
fi

# ---------------------------------------------------------------- D27 30B: blind answers
if ! done_ blind-d27; then
  serve "$(gguf $D27_ID)" d27-30b
  py -m scripts.train.pod_session quality "$OUT/blind/$D27_ID" --url $URL --model-id $D27_ID
  mark blind-d27
fi
stop_server

# ---------------------------------------------------------------- train + convert adapter v2
if ! done_ train-v2; then
  epochs=3
  [ "$(elapsed)" -ge $TRAIN_FULL_LATEST_MIN ] && { epochs=2; log "2 epochs (late start)"; }
  tpy scripts/train/train_lora.py --data "$OUT/data/train.jsonl" --out "$OUT/adapter-v2" \
    --base "$MODELS/base-4b" --seq 2048 --epochs $epochs     --system-file "$REPO/persona/persona.md" | tee "$OUT/train-v2.log"
  mark train-v2
fi
if ! done_ convert-v2; then
  tpy scripts/train/convert_adapter.py "$OUT/adapter-v2" "$OUT/adapter-v2.gguf" --base "$MODELS/base-4b"
  mark convert-v2
fi

# ---------------------------------------------------------------- adapter v2: sweep (scored at home)
if ! done_ eval-v2; then
  serve "$(gguf $FAST_ID)" fast-lora2 --lora "$OUT/adapter-v2.gguf"
  py -m scripts.train.pod_session sweep "$OUT/eval-v2" --url $URL --model-id "$FAST_ID+lora2"
  mark eval-v2
fi
stop_server

# ---------------------------------------------------------------- pack
cp "$PINS" "$OUT/"
tar -czf "$WORK/session2-out.tgz" --exclude=raw-all.jsonl -C "$OUT" .
sha256sum "$WORK/session2-out.tgz" | tee "$OUT/../session2-out.sha256"
log "finished in $(elapsed) min (limit $SESSION_LIMIT_MIN): download $WORK/session2-out.tgz, then terminate the pod"

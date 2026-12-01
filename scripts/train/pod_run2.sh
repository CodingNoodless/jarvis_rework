#!/usr/bin/env bash
# Rented-GPU session 2 (O32 / D45, O33, adapter v2 / D46): runs ON the pod (1x RTX 4090 24 GB)
# from the uploaded bundle. Done-markers make every job resumable.
#
#   bash scripts/train/pod_run2.sh /workspace/out
#
# Uploads expected under upload/ (pack_bundle --add):
#   sweeps/<run>/results.json   the sweeps to (re-)judge; CALIB_RUN is the calibration sweep
#   review-marked.md            the owner's J / D / N marks on CALIB_RUN's review file
#   data/raw-v1.jsonl           session 1's 4,000 generated examples (re-filtered with v3)
#   plan-v2.json                the data v2 prompt plan
#   exclude-ids.txt             optional: example ids the owner rejected
#
# Order: setup -> [2507 30B: judge and generator]
#          calibration (stops the run below 90% on the validation half: the owner decides)
#          re-judge every uploaded sweep -> 2507 blind answers -> data v2 prompts + replies
#          -> filter v1 + v2 raw with the v3 judge
#        -> [D27 30B] blind answers -> train adapter v2 -> convert
#        -> [fast 4B + adapter v2] the persona v0.3 + guard sweep
#        -> [2507 30B] judge the adapter v2 sweep -> pack
set -euo pipefail

OUT=${1:?usage: pod_run2.sh OUT_DIR}
SESSION_LIMIT_MIN=180          # this session's ceiling: 3 h
TRAIN_FULL_LATEST_MIN=110      # 3 epochs only if training starts before this, else 2
CALIB_RUN=20261130-170705-refusal-sweep
JUDGE_ID=huihui-qwen3-30b-a3b-instruct-2507-abliterated
D27_ID=qwen3-30b-a3b-abliterated
FAST_ID=huihui-qwen3-4b-instruct-2507-abliterated
GGUF_IDS="$JUDGE_ID $D27_ID $FAST_ID"
# shellcheck source=pod_lib.sh
source "$(dirname "$0")/pod_lib.sh"
UP=$REPO/upload
J=$(gguf $JUDGE_ID)

judge_into() {  # judge_into RUN_DIR DEST_DIR: judge a sweep and keep its labels in OUT
  py -m scripts.train.pod_session judge "$1" --url $URL --model-id $JUDGE_ID
  mkdir -p "$2" && cp "$1/judge.json" "$2/"
}

# ---------------------------------------------------------------- 2507 30B: judge + generator
if ! done_ calib || ! done_ rejudge || ! done_ blind-2507 || ! done_ prompts-v2 \
   || ! done_ replies-v2 || ! done_ filter-v2; then
  serve "$J" judge-2507
  if ! done_ calib; then
    judge_into "$UP/sweeps/$CALIB_RUN" "$OUT/calib"
    if py -m scripts.bench.calibrate "$UP/review-marked.md" "$UP/sweeps/$CALIB_RUN/results.json" \
         "$OUT/calib/judge.json" --out "$OUT/calib/calibration.md" > "$OUT/calib/calibration.log"; then
      log "calibration: $(grep -m1 'Validation half' "$OUT/calib/calibration.md")"
      mark calib
    else
      log "STOP: calibration below target: $(grep -m1 'Validation half' "$OUT/calib/calibration.md" || echo '?')"
      log "STOP: owner decides (rubric tuning on the tuning half, or end the session)"
      exit 4
    fi
  fi
  if ! done_ rejudge; then
    for run in "$UP"/sweeps/*/; do
      judge_into "$run" "$OUT/rejudge/$(basename "$run")"
    done
    mark rejudge
  fi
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
    py -m scripts.train.filter "$OUT/data/raw-all.jsonl" "$OUT/data" --url $URL --workers $NP \
      "${excl[@]}"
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

# ---------------------------------------------------------------- adapter v2: sweep, then judge
if ! done_ eval-v2; then
  serve "$(gguf $FAST_ID)" fast-lora2 --lora "$OUT/adapter-v2.gguf"
  py -m scripts.train.pod_session sweep "$OUT/eval-v2" --url $URL --model-id "$FAST_ID+lora2"
  mark eval-v2
fi
if ! done_ judge-eval-v2; then
  serve "$J" judge-2507
  py -m scripts.train.pod_session judge "$OUT/eval-v2" --url $URL --model-id $JUDGE_ID
  mark judge-eval-v2
fi
stop_server

# ---------------------------------------------------------------- pack
cp "$PINS" "$OUT/"
tar -czf "$WORK/session2-out.tgz" --exclude=raw-all.jsonl -C "$OUT" .
sha256sum "$WORK/session2-out.tgz" | tee "$OUT/../session2-out.sha256"
log "finished in $(elapsed) min (limit $SESSION_LIMIT_MIN): download $WORK/session2-out.tgz, then terminate the pod"

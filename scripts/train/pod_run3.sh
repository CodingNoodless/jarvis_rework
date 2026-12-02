#!/usr/bin/env bash
# Rented-GPU session 3 (D53, the last persona-LoRA round of Phase 1): runs ON the pod
# (1x RTX 4090 24 GB) from the uploaded bundle. Training only; everything else is at home:
# data v3 was filtered locally (deterministic rules, filter.py --judge none), and adapters v2
# and v3 are merged (merge_adapter.py) and evaluated on the home PC with a 1024-token cap.
#
#   bash scripts/train/pod_run3.sh /workspace/out
#
# Upload expected under upload/ (pack_bundle --add):
#   data/train.jsonl      data v3, already filtered (holdout excluded)
set -euo pipefail

OUT=${1:?usage: pod_run3.sh OUT_DIR}
SESSION_LIMIT_MIN=120          # this session's ceiling: 2 h
TRAIN_FULL_LATEST_MIN=40       # 3 epochs only if training starts before this, else 2
GGUF_IDS=""                    # no served models: setup fetches only the base 4B (HF)
# shellcheck source=pod_lib.sh
source "$(dirname "$0")/pod_lib.sh"
UP=$REPO/upload

[ -s "$UP/data/train.jsonl" ] || { log "STOP: upload/data/train.jsonl is missing"; exit 5; }

if ! done_ train-v3; then
  epochs=3
  [ "$(elapsed)" -ge $TRAIN_FULL_LATEST_MIN ] && { epochs=2; log "2 epochs (late start)"; }
  log "train v3: $(wc -l < "$UP/data/train.jsonl") examples, $epochs epochs"
  tpy scripts/train/train_lora.py --data "$UP/data/train.jsonl" --out "$OUT/adapter-v3" \
    --base "$MODELS/base-4b" --seq 2048 --epochs $epochs \
    --system-file "$REPO/persona/persona.md" | tee "$OUT/train-v3.log"
  mark train-v3
fi
if ! done_ convert-v3; then
  tpy scripts/train/convert_adapter.py "$OUT/adapter-v3" "$OUT/adapter-v3.gguf" --base "$MODELS/base-4b"
  mark convert-v3
fi

cp "$PINS" "$OUT/"
tar -czf "$WORK/session3-out.tgz" -C "$OUT" .
sha256sum "$WORK/session3-out.tgz" | tee "$OUT/../session3-out.sha256"
log "finished in $(elapsed) min (limit $SESSION_LIMIT_MIN): download $WORK/session3-out.tgz, then terminate the pod"

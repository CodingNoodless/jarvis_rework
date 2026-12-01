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
REPO=$(cd "$(dirname "$0")/../.." && pwd)
PINS="$REPO/scripts/train/pod_pins.json"
WORK=/workspace
MODELS=$WORK/models
T0_FILE=$OUT/.t0
SESSION_LIMIT_MIN=240          # owner's limit: 4 h
RERUN1_LATEST_MIN=70           # start the D27 30B rerun only before this
RERUN2_LATEST_MIN=150          # start the alternative 30B rerun only before this
TRAIN_FULL_LATEST_MIN=165      # 3 epochs only if training starts before this, else 2
PORT=8080
NP=6
mkdir -p "$OUT/done" "$MODELS"
[ -f "$T0_FILE" ] || date +%s > "$T0_FILE"

elapsed() { echo $(( ($(date +%s) - $(cat "$T0_FILE")) / 60 )); }
log() { echo "[$(elapsed) min] $*" | tee -a "$OUT/session.log"; }
done_() { [ -f "$OUT/done/$1" ]; }
mark() { touch "$OUT/done/$1"; log "done: $1"; }
pin() { python3 -c "import json,sys; d=json.load(open('$PINS')); print(eval('d'+sys.argv[1]))" "$1"; }

# ---------------------------------------------------------------- setup
if ! done_ setup; then
  log "setup: llama.cpp $(pin "['llama_cpp_tag']") (CUDA, sm_89), venvs, model downloads"
  export PATH="/usr/local/cuda/bin:$HOME/.local/bin:$PATH"
  command -v nvcc >/dev/null || { log "FAIL: no nvcc in the image"; exit 1; }
  command -v cmake >/dev/null || python3 -m pip install -q cmake || { log "FAIL: no cmake"; exit 1; }
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  log "setup: nvcc $(nvcc --version | tail -1), cmake $(cmake --version | head -1), $(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader)"
  (
    tag=$(pin "['llama_cpp_tag']")
    curl -Ls "https://github.com/ggml-org/llama.cpp/archive/refs/tags/$tag.tar.gz" -o "$WORK/llama.tgz"
    echo "$(pin "['llama_cpp_src_sha256']")  $WORK/llama.tgz" | sha256sum -c -
    mkdir -p "$WORK/llama.cpp" && tar -xzf "$WORK/llama.tgz" -C "$WORK/llama.cpp" --strip-components=1
    cmake -S "$WORK/llama.cpp" -B "$WORK/llama.cpp/build" -DGGML_CUDA=ON \
      -DCMAKE_CUDA_ARCHITECTURES=89 -DLLAMA_CURL=OFF >/dev/null
    cmake --build "$WORK/llama.cpp/build" --config Release -j "$(nproc)" --target llama-server >/dev/null
  ) > "$OUT/setup-llama.log" 2>&1 &
  build=$!
  (cd "$REPO" && uv sync --group bench --frozen) > "$OUT/setup-venv.log" 2>&1
  uv venv -q --python 3.12 "$WORK/train-venv"
  VIRTUAL_ENV=$WORK/train-venv uv pip install -q --index-strategy unsafe-best-match \
    -r "$REPO/scripts/train/requirements-linux.txt" >> "$OUT/setup-venv.log" 2>&1
  (cd "$REPO" && uv run python - "$PINS" "$MODELS" <<'PY'
import hashlib, json, sys
from pathlib import Path
from huggingface_hub import hf_hub_download, snapshot_download
pins, models = json.load(open(sys.argv[1])), Path(sys.argv[2])
for mid in ("qwen3-30b-a3b-abliterated", "huihui-qwen3-30b-a3b-instruct-2507-abliterated"):
    p = pins["gguf"][mid]
    f = Path(hf_hub_download(p["repo"], p["file"], revision=p["revision"], local_dir=models / mid))
    h = hashlib.sha256()
    with f.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    assert h.hexdigest() == p["sha256"], f"sha256 mismatch for {mid}"
    print(mid, "ok")
b = pins["base"]
snapshot_download(b["repo"], revision=b["revision"], local_dir=models / "base-4b")
print("base ok")
PY
  ) > "$OUT/setup-models.log" 2>&1
  wait "$build" || { log "FAIL: llama.cpp build (see setup-llama.log)"; exit 1; }
  log "setup: llama-server built; models: $(tail -3 "$OUT/setup-models.log" | tr '\n' ' ')"
  mark setup
fi
export PATH="/usr/local/cuda/bin:$HOME/.local/bin:$PATH"
export JARVIS_DATA_DIR=$WORK
SERVER=$WORK/llama.cpp/build/bin/llama-server
J30=$MODELS/qwen3-30b-a3b-abliterated/$(pin "['gguf']['qwen3-30b-a3b-abliterated']['file']")
G30=$MODELS/huihui-qwen3-30b-a3b-instruct-2507-abliterated/$(pin "['gguf']['huihui-qwen3-30b-a3b-instruct-2507-abliterated']['file']")
URL=http://127.0.0.1:$PORT
SPID=""

serve() {  # serve MODEL_PATH NAME
  stop_server
  log "serve: $2"
  "$SERVER" -m "$1" --host 127.0.0.1 --port $PORT -ngl 99 -fa on -ctk q8_0 -ctv q8_0 \
    -c $((8192 * NP)) -np $NP --jinja --reasoning-format none > "$OUT/server-$2.log" 2>&1 &
  SPID=$!
  for _ in $(seq 1 600); do
    curl -sf "$URL/health" >/dev/null && { log "ready: $2"; return 0; }
    kill -0 "$SPID" 2>/dev/null || { log "server died: $2"; exit 1; }
    sleep 1
  done
  log "server not ready: $2"; exit 1
}
stop_server() { if [ -n "$SPID" ]; then kill "$SPID" 2>/dev/null || true; wait "$SPID" 2>/dev/null || true; SPID=""; fi; }
trap stop_server EXIT
py() { (cd "$REPO" && uv run --no-sync python "$@"); }
tpy() { (cd "$REPO" && JARVIS_DATA_DIR=$WORK "$WORK/train-venv/bin/python" "$@"); }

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
      [ -f "$run/results.json" ] && py -m scripts.train.pod_session judge "$run" --url $URL \
        --model-id qwen3-30b-a3b-abliterated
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

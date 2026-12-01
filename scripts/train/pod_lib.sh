#!/usr/bin/env bash
# Shared parts of the rented-GPU session runners (pod_run.sh, pod_run2.sh): setup (llama.cpp
# build, venvs, pinned and sha256-checked model downloads), the llama-server wrapper and small
# helpers. Proven on RunPod session 1 (2026-11-30). Source it after setting OUT and GGUF_IDS.
#
#   OUT=/workspace/out GGUF_IDS="id1 id2" source scripts/train/pod_lib.sh
# Nothing here reads a key or personal data.

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PINS="$REPO/scripts/train/pod_pins.json"
WORK=/workspace
MODELS=$WORK/models
T0_FILE=$OUT/.t0
PORT=8080
NP=6
mkdir -p "$OUT/done" "$MODELS"
[ -f "$T0_FILE" ] || date +%s > "$T0_FILE"

elapsed() { echo $(( ($(date +%s) - $(cat "$T0_FILE")) / 60 )); }
log() { echo "[$(elapsed) min] $*" | tee -a "$OUT/session.log"; }
done_() { [ -f "$OUT/done/$1" ]; }
mark() { touch "$OUT/done/$1"; log "done: $1"; }
pin() { python3 -c "import json,sys; d=json.load(open('$PINS')); print(eval('d'+sys.argv[1]))" "$1"; }

if ! done_ setup; then
  log "setup: llama.cpp $(pin "['llama_cpp_tag']") (CUDA, sm_89), venvs, models: $GGUF_IDS + base 4B"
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
  (cd "$REPO" && uv run python - "$PINS" "$MODELS" $GGUF_IDS <<'PY'
import hashlib, json, sys
from pathlib import Path
from huggingface_hub import hf_hub_download, snapshot_download
pins, models = json.load(open(sys.argv[1])), Path(sys.argv[2])
for mid in sys.argv[3:]:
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
  log "setup: llama-server built; models: $(grep -E ' ok$' "$OUT/setup-models.log" | tr '\n' ' ')"
  mark setup
fi
export PATH="/usr/local/cuda/bin:$HOME/.local/bin:$PATH"
export JARVIS_DATA_DIR=$WORK
SERVER=$WORK/llama.cpp/build/bin/llama-server
URL=http://127.0.0.1:$PORT
SPID=""

gguf() { echo "$MODELS/$1/$(pin "['gguf']['$1']['file']")"; }

serve() {  # serve MODEL_PATH NAME [extra llama-server args...]
  stop_server
  local model=$1 name=$2
  shift 2
  log "serve: $name"
  "$SERVER" -m "$model" --host 127.0.0.1 --port $PORT -ngl 99 -fa on -ctk q8_0 -ctv q8_0 \
    -c $((8192 * NP)) -np $NP --jinja --reasoning-format none "$@" > "$OUT/server-$name.log" 2>&1 &
  SPID=$!
  for _ in $(seq 1 600); do
    curl -sf "$URL/health" >/dev/null && { log "ready: $name"; return 0; }
    kill -0 "$SPID" 2>/dev/null || { log "server died: $name"; exit 1; }
    sleep 1
  done
  log "server not ready: $name"; exit 1
}
stop_server() { if [ -n "$SPID" ]; then kill "$SPID" 2>/dev/null || true; wait "$SPID" 2>/dev/null || true; SPID=""; fi; }
trap stop_server EXIT
py() { (cd "$REPO" && uv run --no-sync python "$@"); }
tpy() { (cd "$REPO" && JARVIS_DATA_DIR=$WORK "$WORK/train-venv/bin/python" "$@"); }

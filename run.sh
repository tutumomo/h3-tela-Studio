#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

pick_python() {
  if [ -x ".venv/bin/python" ]; then
    echo ".venv/bin/python"
    return
  fi
  if [ -x "$HOME/ComfyUI/venv/bin/python" ] && \
     "$HOME/ComfyUI/venv/bin/python" -c "import fastapi, uvicorn, multipart" 2>/dev/null; then
    echo "$HOME/ComfyUI/venv/bin/python"
    return
  fi
  python3 -m venv .venv >&2
  .venv/bin/pip install -q -r requirements.txt >&2
  echo ".venv/bin/python"
}

PY="$(pick_python)"
export NO_PROXY="${NO_PROXY:-127.0.0.1,localhost}"
export no_proxy="${no_proxy:-127.0.0.1,localhost}"

args=()
if [ -n "${HOST:-}" ]; then args+=(--host "$HOST"); fi
if [ -n "${PORT:-}" ]; then args+=(--port "$PORT"); fi
exec "$PY" app.py ${args[@]+"${args[@]}"}

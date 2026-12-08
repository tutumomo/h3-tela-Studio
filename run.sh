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
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
  echo ".venv/bin/python"
}

PY="$(pick_python)"
export NO_PROXY="${NO_PROXY:-127.0.0.1,localhost}"
export no_proxy="${no_proxy:-127.0.0.1,localhost}"

echo "tela-Studio starting on http://${HOST:-127.0.0.1}:${PORT:-7870}"
exec "$PY" app.py --host "${HOST:-127.0.0.1}" --port "${PORT:-7870}"

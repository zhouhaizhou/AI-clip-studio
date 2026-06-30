#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(pwd)/.venv/bin/python"; [ -x "$PY" ] || PY=python3
echo "== AI Clip Studio 环境检查 =="
command -v "$PY" >/dev/null && echo "python: $($PY --version)" || { echo "缺 python"; exit 1; }
command -v ffmpeg  >/dev/null && echo "ffmpeg: ok"  || { echo "缺 ffmpeg"; exit 1; }
command -v ffprobe >/dev/null && echo "ffprobe: ok" || { echo "缺 ffprobe"; exit 1; }
"$PY" -c "import fastapi, uvicorn, pydantic" 2>/dev/null && echo "py 依赖: ok" \
  || echo "py 依赖缺失，请: $PY -m pip install -e '.[dev]'"
echo "ASR=${ACS_ASR_PROVIDER:-mock} HIGHLIGHT=${ACS_HIGHLIGHT_PROVIDER:-mock}"

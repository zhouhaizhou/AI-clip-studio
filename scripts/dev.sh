#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(pwd)/.venv/bin/python"; [ -x "$PY" ] || PY=python3
export ACS_DB_PATH="${ACS_DB_PATH:-$(pwd)/data/acs.db}"
export ACS_STORAGE_DIR="${ACS_STORAGE_DIR:-$(pwd)/storage}"
PORT="${ACS_PORT:-8788}"
echo "审核台: http://localhost:${PORT}/   (另开终端跑 worker: bash scripts/worker-once.sh)"
exec "$PY" -m uvicorn app.api.main:app --host 0.0.0.0 --port "${PORT}"

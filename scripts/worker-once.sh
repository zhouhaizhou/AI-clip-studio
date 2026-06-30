#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(pwd)/.venv/bin/python"; [ -x "$PY" ] || PY=python3
export ACS_DB_PATH="${ACS_DB_PATH:-$(pwd)/data/acs.db}"
export ACS_STORAGE_DIR="${ACS_STORAGE_DIR:-$(pwd)/storage}"
exec "$PY" -m app.worker.main --once

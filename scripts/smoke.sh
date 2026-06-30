#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(pwd)/.venv/bin/python"; [ -x "$PY" ] || PY=python3
export ACS_DB_PATH="$(pwd)/data/acs.db"
export ACS_STORAGE_DIR="$(pwd)/storage"
PORT="${ACS_PORT:-8799}"
rm -f "$ACS_DB_PATH"* || true

echo "[1/7] 合成样本"
"$PY" -c "from app.core import ffmpeg; ffmpeg.make_synth_sample('storage/sample.mp4', 30)"

echo "[2/7] 起 API"
"$PY" -m uvicorn app.api.main:app --host 127.0.0.1 --port "$PORT" >/tmp/acs_api.log 2>&1 &
API_PID=$!; trap 'kill $API_PID 2>/dev/null || true' EXIT
for i in $(seq 1 40); do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break || sleep 0.3; done
curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && echo "  health ok"

echo "[3/7] 建任务"
TID=$(curl -sf -X POST "http://127.0.0.1:$PORT/api/clips/tasks" \
  -H 'Content-Type: application/json' \
  -d "{\"sourceVideoPath\":\"$(pwd)/storage/sample.mp4\",\"title\":\"smoke\",\"clipCount\":4,\"targetDurations\":[10]}" \
  | "$PY" -c "import sys,json;print(json.load(sys.stdin)['id'])")
echo "  task=$TID"

echo "[4/7] worker 跑一条"
"$PY" -m app.worker.main --once

echo "[5/7] 断言 succeeded + 产物"
STATUS=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID" | "$PY" -c "import sys,json;print(json.load(sys.stdin)['status'])")
[ "$STATUS" = "succeeded" ] || { echo "  期望 succeeded，实际 $STATUS"; cat /tmp/acs_api.log; exit 1; }
for f in artifacts/transcript.json artifacts/highlights.json quality.json; do
  test -s "storage/tasks/$TID/$f" || { echo "  缺产物 $f"; exit 1; }; done
echo "  artifacts ok"

echo "[6/7] 预览可访问 + 审核动作"
AID=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID/assets" | "$PY" -c "import sys,json;d=json.load(sys.stdin);print(next(a['id'] for a in d if a['status']=='preview_ready'))")
PURL=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID/assets" | "$PY" -c "import sys,json;d=json.load(sys.stdin);print(next(a['previewUrl'] for a in d if a['status']=='preview_ready'))")
curl -sf "http://127.0.0.1:$PORT$PURL" -o /tmp/acs_preview.mp4 && test -s /tmp/acs_preview.mp4 && echo "  预览可下载"
curl -sf -X POST "http://127.0.0.1:$PORT/api/clips/assets/$AID/review" -H 'Content-Type: application/json' -d '{"action":"approve"}' >/dev/null
KEPT=$(curl -sf "http://127.0.0.1:$PORT/api/clips/analytics/summary" | "$PY" -c "import sys,json;print(json.load(sys.stdin)['kept'])")
[ "$KEPT" -ge 1 ] || { echo "  保留埋点未写入"; exit 1; }
echo "  审核动作 + 埋点 ok"

echo "[7/7] pytest"
"$PY" -m pytest -q

echo "SMOKE PASS ✅"

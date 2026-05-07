#!/usr/bin/env bash
# VideoEngine 一鍵啟動腳本
# 功能：啟動 API tunnel + 前端 tunnel，自動更新 VITE_API_URL 並 rebuild
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CLOUDFLARED="${SCRIPT_DIR}/cloudflared"
FRONTEND_DIR="${SCRIPT_DIR}/frontend"
API_LOG=/tmp/tunnel_api.log
FE_LOG=/tmp/tunnel_fe.log

# ── 前置確認 ──────────────────────────────────────────────────────
if [ ! -f "$CLOUDFLARED" ]; then
  echo "[ERROR] cloudflared not found at $CLOUDFLARED"
  echo "  Run: curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o ${CLOUDFLARED} && chmod +x ${CLOUDFLARED}"
  exit 1
fi

# ── API server 確認 ────────────────────────────────────────────────
if ! curl -s http://localhost:8001/health > /dev/null 2>&1; then
  echo "[WARN] API server not running on :8001"
  echo "  Start with: cd ${SCRIPT_DIR}/api && python -m uvicorn main:app --host 0.0.0.0 --port 8001"
fi

# ── 啟動 API tunnel ────────────────────────────────────────────────
echo "[1/4] Starting API tunnel (localhost:8001)..."
> "$API_LOG"
"$CLOUDFLARED" tunnel --url http://localhost:8001 --no-autoupdate --logfile "$API_LOG" &
API_PID=$!

# Wait for API tunnel URL
for i in $(seq 1 20); do
  API_URL=$(grep -o 'https://[a-z0-9.-]*trycloudflare\.com' "$API_LOG" 2>/dev/null | head -1)
  [ -n "$API_URL" ] && break
  sleep 1
done

if [ -z "$API_URL" ]; then
  echo "[ERROR] Failed to get API tunnel URL. Check $API_LOG"
  kill $API_PID 2>/dev/null
  exit 1
fi
echo "  API URL: $API_URL"

# ── 更新前端 VITE_API_URL 並 rebuild ──────────────────────────────
echo "[2/4] Updating VITE_API_URL and rebuilding frontend..."
echo "VITE_API_URL=${API_URL}" > "${FRONTEND_DIR}/.env.production"
(cd "$FRONTEND_DIR" && npm run build 2>&1 | grep -E "built|error" | head -3)
echo "  Frontend rebuilt with VITE_API_URL=${API_URL}"

# ── 啟動前端 preview ───────────────────────────────────────────────
echo "[3/4] Starting frontend preview (localhost:5174)..."
# Kill any existing process on :5174
fuser -k 5174/tcp 2>/dev/null || lsof -ti:5174 | xargs kill -9 2>/dev/null || true
sleep 1
nohup bash -c "cd '${FRONTEND_DIR}' && npm run preview" > /tmp/frontend_server.log 2>&1 &
FE_SERVER_PID=$!
sleep 3

# ── 啟動前端 tunnel ────────────────────────────────────────────────
> "$FE_LOG"
"$CLOUDFLARED" tunnel --url http://localhost:5174 --no-autoupdate --logfile "$FE_LOG" &
FE_PID=$!

for i in $(seq 1 20); do
  FE_URL=$(grep -o 'https://[a-z0-9.-]*trycloudflare\.com' "$FE_LOG" 2>/dev/null | head -1)
  [ -n "$FE_URL" ] && break
  sleep 1
done

if [ -z "$FE_URL" ]; then
  echo "[ERROR] Failed to get frontend tunnel URL. Check $FE_LOG"
fi

# ── 輸出結果 ───────────────────────────────────────────────────────
echo ""
echo "══════════════════════════════════════════════════════════"
echo "  VideoEngine 已啟動"
echo ""
echo "  🌐 前端（PWA）: $FE_URL"
echo "  🔌 API:         $API_URL"
echo ""
echo "  本機開發: http://localhost:5173 (npm run dev)"
echo "══════════════════════════════════════════════════════════"
echo ""
echo "按 Ctrl+C 停止所有服務"

trap "kill $API_PID $FE_PID $FE_SERVER_PID 2>/dev/null; echo 'All tunnels stopped'" EXIT
wait $API_PID

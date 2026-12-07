#!/usr/bin/env bash
# Start Next.js — webpack, not Turbopack (Turbopack leaked ~22GB and OOM-killed localhost).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WEB="$ROOT/web"
PORT="${OPENROLE_WEB_PORT:-3000}"

cd "$WEB"
export NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://127.0.0.1:8000}"
unset npm_config_devdir

if command -v lsof >/dev/null 2>&1; then
  stale_pids=$(lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "${stale_pids:-}" ]]; then
    echo "Stopping stale process(es) on port $PORT: $stale_pids"
    kill $stale_pids 2>/dev/null || true
    sleep 0.5
    kill -9 $stale_pids 2>/dev/null || true
  fi
fi

LOCK="$WEB/.next/dev/lock"
if [[ -f "$LOCK" ]]; then
  echo "Removing stale Next.js dev lock"
  rm -f "$LOCK"
fi

echo "OpenRole web → http://127.0.0.1:$PORT (API: $NEXT_PUBLIC_API_URL, webpack)"
exec node --max-old-space-size=4096 "$WEB/node_modules/next/dist/bin/next" \
  dev --webpack --port "$PORT" --hostname 127.0.0.1

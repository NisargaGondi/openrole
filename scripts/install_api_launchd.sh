#!/usr/bin/env bash
# Install/start OpenRole API via launchd so Cursor agent teardown cannot kill it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/scripts/com.openrole.api.plist"
DEST="$HOME/Library/LaunchAgents/com.openrole.api.plist"
LABEL="gui/${UID:-$(id -u)}/com.openrole.api"

mkdir -p "$HOME/Library/LaunchAgents"
cp "$SRC" "$DEST"
: > /tmp/openrole-api.log

launchctl bootout "$LABEL" 2>/dev/null || true
sleep 0.4
if command -v lsof >/dev/null 2>&1; then
  pids=$(lsof -ti tcp:8000 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "${pids:-}" ]]; then
    kill $pids 2>/dev/null || true
    sleep 0.4
    kill -9 $pids 2>/dev/null || true
  fi
fi
launchctl bootstrap "gui/${UID:-$(id -u)}" "$DEST"
launchctl enable "$LABEL" 2>/dev/null || true
launchctl kickstart -k "$LABEL"
echo "launchd: $LABEL"
echo "OpenRole API → http://127.0.0.1:8000  (log: /tmp/openrole-api.log)"

#!/usr/bin/env bash
# Install/start OpenRole web via launchd so Cursor agent teardown cannot kill it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/scripts/com.openrole.web.plist"
DEST="$HOME/Library/LaunchAgents/com.openrole.web.plist"
LABEL="gui/${UID:-$(id -u)}/com.openrole.web"

mkdir -p "$HOME/Library/LaunchAgents"
cp "$SRC" "$DEST"
# Truncate log so we can see this boot
: > /tmp/openrole-web.log

launchctl bootout "$LABEL" 2>/dev/null || true
sleep 0.4
# Free port in case a zombie still holds it
if command -v lsof >/dev/null 2>&1; then
  pids=$(lsof -ti tcp:3000 -sTCP:LISTEN 2>/dev/null || true)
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
echo "OpenRole web → http://127.0.0.1:3000  (log: /tmp/openrole-web.log)"

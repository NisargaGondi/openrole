#!/usr/bin/env bash
# Prefer launchd (survives Cursor). Falls back to a double-fork only if launchctl fails.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "$(uname -s)" == "Darwin" ]] && command -v launchctl >/dev/null 2>&1; then
  exec bash "$ROOT/scripts/install_web_launchd.sh"
fi
echo "launchctl not available — using nohup fallback (may die when Cursor ends)"
exec bash "$ROOT/scripts/run_web.sh"

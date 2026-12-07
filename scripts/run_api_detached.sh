#!/usr/bin/env bash
# Prefer double-fork daemon (survives Cursor). launchd fails on paths with apostrophes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec bash "$ROOT/scripts/start_api_daemon.sh"

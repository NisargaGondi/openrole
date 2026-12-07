#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# Cursor/agent sandboxes set PLAYWRIGHT_BROWSERS_PATH to a temp cache that
# does not contain Patchright's Chromium — always use the user browser cache.
unset PLAYWRIGHT_BROWSERS_PATH
# Exclude data/output/web churn — reload storms were hanging /api/jobs for ~30s.
exec "$ROOT/.venv/bin/uvicorn" openrole.api.main:app \
  --reload \
  --reload-dir "$ROOT/src" \
  --host 127.0.0.1 \
  --port 8000

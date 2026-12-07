#!/usr/bin/env bash
# Keep one CareerShift Chromium window open for fast people search (local Unix socket).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# Avoid Cursor sandbox browser path (missing Patchright Chromium).
unset PLAYWRIGHT_BROWSERS_PATH
exec "$ROOT/.venv/bin/python" -m openrole.scrapers.careershift_daemon run

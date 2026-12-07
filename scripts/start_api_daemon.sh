#!/usr/bin/env bash
# Start OpenRole API detached from the current terminal/Cursor session.
# Survives Cursor chat teardown (unlike run_api.sh started from agents).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if command -v lsof >/dev/null 2>&1; then
  pids=$(lsof -ti tcp:8000 -sTCP:LISTEN 2>/dev/null || true)
  if [[ -n "${pids:-}" ]]; then
    kill $pids 2>/dev/null || true
    sleep 0.4
    kill -9 $pids 2>/dev/null || true
  fi
fi

"$ROOT/.venv/bin/python" <<'PY'
import os, sys, time, urllib.request

root = os.getcwd()
log = open("/tmp/openrole-api.log", "a")
env = os.environ.copy()
env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
env["PATH"] = "/opt/homebrew/bin:/usr/bin:/bin:" + env.get("PATH", "")

if os.fork() > 0:
    time.sleep(2.0)
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/api/dashboard", timeout=5) as r:
            print(f"HTTP {r.status} — OpenRole API → http://127.0.0.1:8000")
            print("log: /tmp/openrole-api.log")
    except Exception as e:
        print(f"started but health check failed: {e}", file=sys.stderr)
        print("See /tmp/openrole-api.log", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)

os.setsid()
if os.fork() > 0:
    os._exit(0)

os.chdir(root)
os.umask(0)
devnull = open(os.devnull, "r")
os.dup2(devnull.fileno(), 0)
os.dup2(log.fileno(), 1)
os.dup2(log.fileno(), 2)

uvicorn = os.path.join(root, ".venv/bin/uvicorn")
os.execve(
    uvicorn,
    [uvicorn, "openrole.api.main:app", "--host", "127.0.0.1", "--port", "8000"],
    env,
)
PY

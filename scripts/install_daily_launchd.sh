#!/usr/bin/env bash
# Run OpenRole's daily routine every morning via launchd (macOS).
#   bash scripts/install_daily_launchd.sh            # 07:30 every day
#   bash scripts/install_daily_launchd.sh 08:15      # another time
#   bash scripts/install_daily_launchd.sh --uninstall
# If the Mac is asleep at that time, launchd runs it when the Mac wakes.
# Log: data/logs/daily.log. The routine never sends, submits or drafts by itself.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="com.openrole.daily"
DEST="$HOME/Library/LaunchAgents/$NAME.plist"
DOMAIN="gui/$(id -u)"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout "$DOMAIN/$NAME" 2>/dev/null || true
  rm -f "$DEST"
  echo "Removed $NAME"
  exit 0
fi

TIME="${1:-07:30}"
if [[ ! "$TIME" =~ ^([01]?[0-9]|2[0-3]):([0-5][0-9])$ ]]; then
  echo "Time must be HH:MM (24h), got: $TIME" >&2
  exit 2
fi
HOUR=$((10#${BASH_REMATCH[1]}))
MINUTE=$((10#${BASH_REMATCH[2]}))
mkdir -p "$ROOT/data/logs" "$HOME/Library/LaunchAgents"

"$ROOT/.venv/bin/python" - "$DEST" "$ROOT" "$HOUR" "$MINUTE" <<'PY'
import plistlib, sys
dest, root, hour, minute = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
plist = {
    "Label": "com.openrole.daily",
    "ProgramArguments": [f"{root}/.venv/bin/python", f"{root}/scripts/run_daily.py"],
    "WorkingDirectory": root,
    "StartCalendarInterval": {"Hour": hour, "Minute": minute},
    "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED": "1"},
    "StandardOutPath": f"{root}/data/logs/daily.log",
    "StandardErrorPath": f"{root}/data/logs/daily.log",
    "ProcessType": "Background",
    "LowPriorityIO": True,
    "Nice": 5,
}
with open(dest, "wb") as fh:
    plistlib.dump(plist, fh)
PY

launchctl bootout "$DOMAIN/$NAME" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$DEST"
printf "Installed %s: every day at %02d:%02d\nLog: %s\nRun now: launchctl kickstart %s/%s\n" \
  "$NAME" "$HOUR" "$MINUTE" "$ROOT/data/logs/daily.log" "$DOMAIN" "$NAME"

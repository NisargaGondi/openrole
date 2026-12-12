#!/usr/bin/env bash
# Run OpenRole's daily routine every morning via launchd (macOS).
#   bash scripts/install_daily_launchd.sh            # 07:30 every day
#   bash scripts/install_daily_launchd.sh 08:15      # another time
#   bash scripts/install_daily_launchd.sh --uninstall
# If the Mac is asleep at that time, launchd runs it when the Mac wakes. A second job,
# com.openrole.daily-catchup, checks at :00 and :30 (and on wake) and finishes today's run
# when a step failed or the Mac slept through it. To wake the Mac a minute before (admin):
#   sudo pmset repeat wakeorpoweron MTWRFSU HH:MM:00
# Log: data/logs/daily.log. The routine never sends, submits or drafts by itself.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="com.openrole.daily"
DEST="$HOME/Library/LaunchAgents/$NAME.plist"
CATCHUP="com.openrole.daily-catchup"
CATCHUP_DEST="$HOME/Library/LaunchAgents/$CATCHUP.plist"
DOMAIN="gui/$(id -u)"

if [[ "${1:-}" == "--uninstall" ]]; then
  for job in "$NAME" "$CATCHUP"; do
    launchctl bootout "$DOMAIN/$job" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$job.plist"
  done
  echo "Removed $NAME and $CATCHUP"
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

"$ROOT/.venv/bin/python" - "$DEST" "$CATCHUP_DEST" "$ROOT" "$HOUR" "$MINUTE" <<'PY'
import plistlib, sys
dest, catchup_dest, root, hour, minute = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
# "Standard", not "Background": Background throttles CPU, disk and network for the whole run.
common = {
    "WorkingDirectory": root,
    "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED": "1"},
    "StandardOutPath": f"{root}/data/logs/daily.log",
    "StandardErrorPath": f"{root}/data/logs/daily.log",
    "ProcessType": "Standard",
    "Nice": 5,
}
run = [f"{root}/.venv/bin/python", f"{root}/scripts/run_daily.py"]
jobs = {
    dest: {"Label": "com.openrole.daily", "ProgramArguments": run,
           "StartCalendarInterval": {"Hour": hour, "Minute": minute}, **common},
    catchup_dest: {"Label": "com.openrole.daily-catchup", "ProgramArguments": [*run, "--catch-up"],
                   # Calendar times, not StartInterval: launchd runs a time it slept through on wake.
                   "StartCalendarInterval": [{"Minute": 0}, {"Minute": 30}], **common},
}
for path, plist in jobs.items():
    with open(path, "wb") as fh:
        plistlib.dump(plist, fh)
PY

for job in "$NAME" "$CATCHUP"; do
  launchctl bootout "$DOMAIN/$job" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$HOME/Library/LaunchAgents/$job.plist"
done
printf "Installed %s: every day at %02d:%02d\nInstalled %s: finishes a missed or failed run (:00 and :30, and on wake)\nLog: %s\nRun now: launchctl kickstart %s/%s\n" \
  "$NAME" "$HOUR" "$MINUTE" "$CATCHUP" "$ROOT/data/logs/daily.log" "$DOMAIN" "$NAME"

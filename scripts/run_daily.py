#!/usr/bin/env python3
"""Run OpenRole's daily routine once: Scout, inbox, follow-ups -> digest.

    python scripts/run_daily.py               # what launchd runs each morning
    python scripts/run_daily.py --skip-scout  # inbox + follow-ups only (fast)
    python scripts/run_daily.py --catch-up    # launchd at :00/:30: finish today's run if needed

Never sends, submits or drafts by itself. See src/openrole/scheduler/daily.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-scout", action="store_true")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--max-minutes", type=float, default=None, help="hard stop (default: DAILY_MAX_MINUTES)")
    ap.add_argument("--catch-up", action="store_true",
                    help="finish today's run if a step failed or the Mac slept through it")
    args = ap.parse_args()

    from openrole.config import get_settings
    from openrole.scheduler.daily import catch_up, run_daily

    max_minutes = args.max_minutes or get_settings().daily_max_minutes
    if args.catch_up:
        digest = catch_up(notify=not args.no_notify, max_minutes=max_minutes)
        if digest.get("skipped"):
            return 0  # quiet: launchd asks twice an hour
    else:
        digest = run_daily(
            skip_scout=args.skip_scout,
            notify=not args.no_notify,
            trigger="schedule",
            max_minutes=max_minutes,
        )
    print(json.dumps(digest, indent=1, default=str)[:6000])
    return 0 if digest.get("status") in ("done", None) or digest.get("skipped") else 1


if __name__ == "__main__":
    sys.exit(main())

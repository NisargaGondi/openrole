#!/usr/bin/env python3
"""Archive discovered/researching jobs older than SCOUT_MAX_AGE_DAYS.

Does not touch Applied / Interview / Offer. Unknown posted dates are kept.
"""

from __future__ import annotations

import argparse
import json
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive stale discovered jobs")
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=None,
        help="Override SCOUT_MAX_AGE_DAYS (default: settings / 30)",
    )
    parser.add_argument("--yes", action="store_true", help="Required to actually write")
    args = parser.parse_args()

    if not args.yes:
        print("Re-run with --yes to archive stale discovered/researching jobs.")
        return 1

    from openrole.config import get_settings
    from openrole.db.repository import archive_stale_discovered_jobs
    from openrole.db.session import init_db

    init_db()
    days = args.max_age_days
    if days is None:
        days = int(get_settings().scout_max_age_days or 30)
    result = archive_stale_discovered_jobs(max_age_days=int(days))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

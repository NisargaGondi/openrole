"""Read connected mailboxes and update outreach replies and job statuses.

    python scripts/sync_inbox.py            # dry run: shows what would change
    python scripts/sync_inbox.py --apply
    python scripts/sync_inbox.py --mbox ~/Takeout/Mail/All.mbox --account you@example.com

Read-only on the mailbox. Writes only to OpenRole's database (with --apply).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openrole.agents.inbox_sync import sync_inbox  # noqa: E402
from openrole.integrations.gmail_reader import MboxMailbox  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=int, default=200)
    ap.add_argument("--mbox", help="a local .mbox export instead of the Gmail API")
    ap.add_argument("--account", help="the mailbox owner's address (needed with --mbox)")
    args = ap.parse_args()
    sources = None
    if args.mbox:
        if not args.account:
            sys.exit("--account is required with --mbox")
        sources = [MboxMailbox(Path(args.mbox).expanduser(), args.account)]
    result = sync_inbox(apply=args.apply, sources=sources, since_days=args.days)
    if result.get("error"):
        sys.exit(result["error"])
    print("accounts:", ", ".join(result["accounts"]))
    for key in ("sent_dates_backfilled", "drafts_found_sent", "signals"):
        print(f"{key}: {result[key]}")
    for key in ("replies", "bounces", "linkedin_accepted", "status_changes", "possible", "unmatched"):
        items = result[key]
        print(f"\n{key}: {len(items)}")
        for item in items[:40]:
            print("  ", json.dumps(item, ensure_ascii=False)[:220])
    print("\napplied" if args.apply else "\ndry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()

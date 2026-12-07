"""Find recruiters and Carnegie Mellon alumni for roles he is pursuing.

For each company with an application in progress (applied, assessment,
interviewing) or a prepared role with drafts, run the warm search once on the
best role there, link the other roles at that company, then (with --draft)
research the new people and write drafts. Nothing is sent: drafts wait on the
Send page, warmest first. The daily routine does the same for companies not
searched yet (WARM_CONTACTS_DAILY_MAX per morning).

  python scripts/find_warm_contacts.py --dry-run
  python scripts/find_warm_contacts.py --draft
  python scripts/find_warm_contacts.py --job <job-id> --draft
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openrole.agents.warm_contacts import add_warm_contacts, research_and_draft, run_warm_batch  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", help="one job id instead of all pursued roles")
    parser.add_argument("--max-companies", type=int, default=40)
    parser.add_argument("--unsearched-only", action="store_true", help="skip companies already searched")
    parser.add_argument("--dry-run", action="store_true", help="search and report; save nothing")
    parser.add_argument("--draft", action="store_true", help="research the new people and write drafts")
    args = parser.parse_args()

    if args.job:
        result = add_warm_contacts(args.job, dry_run=args.dry_run)
        print(json.dumps(result, indent=1, default=str))
        ids = [a["id"] for a in result.get("added", []) if a.get("id")]
        if args.draft and ids and not args.dry_run:
            print(f"drafted {research_and_draft(args.job, ids)}")
        return 0
    summary = run_warm_batch(max_companies=args.max_companies, unsearched_only=args.unsearched_only,
                             draft=args.draft, dry_run=args.dry_run, on_line=lambda line: print(line, flush=True))
    summary.pop("people", None)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

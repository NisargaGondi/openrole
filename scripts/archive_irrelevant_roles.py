#!/usr/bin/env python3
"""Archive Discovered roles that don't fit him. Reversible.

Same rules Scout applies after every run (see openrole.agents.role_cleanup): ruled out, too senior
(2+ years over; one year over stays as a reach role), off target (relevance < 40), and old + weak
matches. Roles with work started and shortlisted roles always stay.

  .venv/bin/python scripts/archive_irrelevant_roles.py            # dry run: counts and examples
  .venv/bin/python scripts/archive_irrelevant_roles.py --apply
  .venv/bin/python scripts/archive_irrelevant_roles.py --undo <batch>
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _company(row: dict) -> str:
    company = row.get("company")
    return company if isinstance(company, str) else (company or {}).get("name") or ""


def main() -> None:
    from openrole.agents.role_cleanup import archive_roles, plan_archive, undo_batch

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="archive them (default: dry run)")
    parser.add_argument("--undo", metavar="BATCH", help="restore every role archived in BATCH")
    args = parser.parse_args()

    if args.undo:
        print(f"Restored {undo_batch(args.undo)} role(s) from batch {args.undo}.")
        return

    now = datetime.now(timezone.utc)
    picked = plan_archive(now=now)
    by_kind = Counter(why.split(":")[0] for _, why in picked)
    print(f"{len(picked)} Discovered role(s) to archive:")
    for kind, count in by_kind.most_common():
        print(f"  {count:4}  {kind}")
    if not args.apply:
        for kind in by_kind:
            print(f"\n  {kind}, e.g.:")
            for row in [r for r, why in picked if why.startswith(kind)][:4]:
                print(f"    {_company(row)} — {row.get('title')} (relevance {row.get('scout_score')})")
        print("\nDry run. Add --apply to archive them.")
        return

    batch = "cleanup-" + now.strftime("%Y%m%d-%H%M%S")
    archived = archive_roles(picked, batch, now)
    out = ROOT / "data" / f"archived-{batch}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["job_id", "company", "title", "relevance", "shortlist", "source", "reason"])
        for row, why in archived:
            writer.writerow([row["id"], _company(row), row.get("title"), row.get("scout_score"),
                             row.get("shortlist_status"), row.get("source_platform"), why])
    print(f"\nArchived {len(archived)} role(s) as batch {batch}. List: {out}")
    print(f"Undo: .venv/bin/python scripts/archive_irrelevant_roles.py --undo {batch}")


if __name__ == "__main__":
    main()

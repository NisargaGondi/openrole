#!/usr/bin/env python3
"""Archive Discovered roles that don't fit, before a big Scout run. Reversible.

Archives a Discovered role with no work started (no contacts, drafts, messages,
application draft or prepared package) when:
  1. ruled out    - the shortlist rules him out (non-US office, citizenship/clearance, PhD, visa…)
  2. too senior   - the shortlist calls it a stretch: a senior role, or 2+ more years than he has
                    (asking for just one more year keeps it, as a reach role)
  3. off target   - relevance below 40 and not shortlisted
  4. old + weak   - found over 45 days ago, still unverified, posting date unknown or over 45 days,
                    relevance below 50
Shortlisted roles, relevant unverified roles and anything he has worked on stay.

Each archived role records why and its previous status, so a batch can be undone.

  .venv/bin/python scripts/archive_irrelevant_roles.py            # dry run: counts and examples
  .venv/bin/python scripts/archive_irrelevant_roles.py --apply
  .venv/bin/python scripts/archive_irrelevant_roles.py --undo <batch>
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

MIN_RELEVANCE = 40
OLD_DAYS = 45
OLD_MAX_RELEVANCE = 50
WORK_STAGES = ("people", "research", "outreach", "apply")
YEARS_OVER = re.compile(r"Minimum (\d+) years exceeds the configured (\d+)")


def _days(value: str | None, now: datetime) -> int | None:
    if not value:
        return None
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (now - (when if when.tzinfo else when.replace(tzinfo=timezone.utc))).days


def work_started(row: dict) -> bool:
    stages = row.get("pipeline") or {}
    return bool(
        row.get("contact_count") or row.get("draft_count") or row.get("outreach_sent")
        or row.get("sent_email_count") or row.get("application_draft")
        or any(stages.get(k) in ("done", "running", "failed") for k in WORK_STAGES)
    )


def archive_reason(row: dict, now: datetime) -> str | None:
    """Why a Discovered role should be archived, or None to keep it."""
    if row.get("status") != "discovered" or work_started(row):
        return None
    status = row.get("shortlist_status")
    relevance = row.get("scout_score") or 0
    if status == "ineligible":
        return "ruled out" + (f": {row['fit_reject_reason']}" if row.get("fit_reject_reason") else "")
    if status == "stretch":
        return "too senior" + (f": {row['fit_reject_reason']}" if row.get("fit_reject_reason") else "")
    if status == "shortlist":
        return None
    if relevance < MIN_RELEVANCE:
        return f"off target: relevance {relevance}"
    found, posted = _days(row.get("created_at"), now), _days(row.get("posted_at"), now)
    if (status == "needs_evidence" and found is not None and found > OLD_DAYS
            and (posted is None or posted > OLD_DAYS) and relevance < OLD_MAX_RELEVANCE):
        return f"old + weak match: found {found} days ago, relevance {relevance}"
    return None


def is_reach(job_id: str) -> bool:
    """A stretch only because the posting asks for one more year than he has."""
    from openrole.agents.shortlist import assess_shortlist
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return False
        evidence = assess_shortlist(title=job.title, description=job.description, locations=job.locations,
                                    raw=job.raw_payload or {}).evidence
    stretch = [e["reason"] for e in evidence if e["status"] == "stretch"]
    gaps = [int(m.group(1)) - int(m.group(2)) for reason in stretch if (m := YEARS_OVER.search(reason))]
    return bool(stretch) and len(gaps) == len(stretch) and max(gaps) <= 1


def _company(row: dict) -> str:
    company = row.get("company")
    return company if isinstance(company, str) else (company or {}).get("name") or ""


def plan(now: datetime) -> list[tuple[dict, str]]:
    from openrole.api.routes.jobs import list_jobs

    listed = list_jobs(limit=100_000)
    rows = listed if isinstance(listed, list) else listed.get("jobs") or []
    picked = []
    for row in rows:
        why = archive_reason(row, now)
        if not why:
            continue
        # Scout's own hard rule (fit_reject_reason) already found it too senior: no reach exception.
        if why.startswith("too senior") and not row.get("fit_reject_reason") and is_reach(row["id"]):
            continue
        picked.append((row, why))
    return picked


def apply(picked: list[tuple[dict, str]], batch: str, now: datetime) -> int:
    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import sync_kanban_column_from_job
    from openrole.db.session import session_scope

    done = 0
    with session_scope() as session:
        for row, why in picked:
            job = session.get(Job, row["id"])
            if job is None or job.status != JobStatus.DISCOVERED:
                continue
            payload = dict(job.raw_payload or {})
            payload["archived"] = {"batch": batch, "at": now.isoformat(), "reason": why,
                                   "from_status": job.status.value}
            job.raw_payload = payload
            job.status = JobStatus.ARCHIVED
            sync_kanban_column_from_job(session, job)
            done += 1
    return done


def undo(batch: str) -> int:
    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import sync_kanban_column_from_job
    from openrole.db.session import session_scope
    from sqlalchemy import select

    restored = 0
    with session_scope() as session:
        for job in session.scalars(select(Job).where(Job.status == JobStatus.ARCHIVED)):
            mark = (job.raw_payload or {}).get("archived") or {}
            if mark.get("batch") != batch:
                continue
            payload = dict(job.raw_payload)
            payload.pop("archived", None)
            job.raw_payload = payload
            job.status = JobStatus(mark.get("from_status") or "discovered")
            sync_kanban_column_from_job(session, job)
            restored += 1
    return restored


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="archive them (default: dry run)")
    parser.add_argument("--undo", metavar="BATCH", help="restore every role archived in BATCH")
    args = parser.parse_args()

    if args.undo:
        print(f"Restored {undo(args.undo)} role(s) from batch {args.undo}.")
        return

    now = datetime.now(timezone.utc)
    picked = plan(now)
    by_kind = Counter(why.split(":")[0] for _, why in picked)
    print(f"{len(picked)} Discovered role(s) to archive:")
    for kind, count in by_kind.most_common():
        print(f"  {count:4}  {kind}")
    if not args.apply:
        for kind in by_kind:
            examples = [r for r, why in picked if why.startswith(kind)][:4]
            print(f"\n  {kind}, e.g.:")
            for row in examples:
                print(f"    {_company(row)} — {row.get('title')} (relevance {row.get('scout_score')})")
        print("\nDry run. Add --apply to archive them.")
        return

    batch = "cleanup-" + now.strftime("%Y%m%d-%H%M%S")
    count = apply(picked, batch, now)
    out = ROOT / "data" / f"archived-{batch}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["job_id", "company", "title", "relevance", "shortlist", "source", "reason"])
        for row, why in picked:
            writer.writerow([row["id"], _company(row), row.get("title"), row.get("scout_score"),
                             row.get("shortlist_status"), row.get("source_platform"), why])
    print(f"\nArchived {count} role(s) as batch {batch}. List: {out}")
    print(f"Undo: .venv/bin/python scripts/archive_irrelevant_roles.py --undo {batch}")


if __name__ == "__main__":
    main()

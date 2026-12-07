"""Store the employer's original posting text on open jobs that lack it.

    python scripts/refresh_source_requirements.py            # dry run
    python scripts/refresh_source_requirements.py --apply

Only DISCOVERED / REVIEWING jobs whose shortlist check says "Full source
requirements need to be checked" or "Employer description is missing", and
only public ATS URLs (Greenhouse, Ashby, Lever, Workday, and company pages
with a Greenhouse gh_jid). Job statuses are never changed. Prints how the
shortlist gate moves.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import select  # noqa: E402

from openrole.agents.shortlist import assess_shortlist  # noqa: E402
from openrole.agents.source_refresh import refresh_job_source  # noqa: E402
from openrole.db.models import Job, JobStatus  # noqa: E402
from openrole.db.session import session_scope  # noqa: E402
from openrole.util.parallel import parallel_map  # noqa: E402

_NEEDS_SOURCE = {"Full source requirements need to be checked", "Employer description is missing"}


def _gate(job) -> tuple[str, list[str]]:
    a = assess_shortlist(title=job.title or "", description=job.description, locations=job.locations,
                         raw=job.raw_payload or {})
    return a.status, [e["reason"] for e in a.evidence if e["status"] != "shortlist"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--recheck", action="store_true",
                    help="also re-read jobs refreshed before (updates last-seen for postings still open)")
    args = ap.parse_args()

    todo = []
    with session_scope() as session:
        for job in session.scalars(select(Job).where(Job.status.in_((JobStatus.DISCOVERED, JobStatus.REVIEWING)))):
            _, reasons = _gate(job)
            refreshed = ((job.raw_payload or {}).get("source_refresh") or {}).get("status") in {"ok", "closed"}
            if _NEEDS_SOURCE.intersection(reasons) or (args.recheck and refreshed):
                todo.append(job.id)
    print(f"{len(todo)} open job(s) without the employer's requirement text")

    def run(job_id: str):
        with session_scope() as session:
            job = session.get(Job, job_id)
            before, _ = _gate(job)
            result = refresh_job_source(session, job)
            job = session.get(Job, job_id)
            after, reasons = _gate(job)
            fit = ((job.raw_payload or {}).get("scout") or {}).get("relevance_score") or 0
            row = (result["status"], before, after, fit, job.company.name if job.company else "?", job.title, reasons)
            if args.apply:
                session.commit()
            else:
                session.rollback()
            return row

    rows = parallel_map(run, todo, max_workers=8, on_error=lambda _j, e: ("error", "?", "?", 0, "?", str(e)[:80], []),
                        thread_name_prefix="source")
    print("fetch:", dict(Counter(r[0] for r in rows)))
    print("gate moves:", dict(Counter(f"{r[1]} -> {r[2]}" for r in rows if r[0] == "ok")))
    for r in sorted((r for r in rows if r[0] == "ok" and r[2] == "shortlist"), key=lambda r: -r[3]):
        print(f"  cleared  {r[3]:>3} {r[4]} · {r[5]}")
    for r in sorted((r for r in rows if r[0] == "ok" and r[2] != "shortlist"), key=lambda r: -r[3])[:25]:
        print(f"  {r[2]:<14} {r[3]:>3} {r[4]} · {r[5]}: {'; '.join(r[6])[:140]}")
    print("applied" if args.apply else "dry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()

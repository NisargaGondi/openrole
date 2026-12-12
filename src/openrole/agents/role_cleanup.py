"""Keep the Discovered board to roles that fit him.

Scout runs ``auto_clean`` after every run; ``scripts/archive_irrelevant_roles.py`` runs the same
rules by hand. A Discovered role with no work started (no contacts, drafts, messages, application
draft or prepared package) is archived when:

1. ruled out  - the shortlist rules him out (non-US office, citizenship/clearance, PhD, visa…)
2. too senior - the shortlist calls it a stretch: a senior role, or 2+ more years than he has
                (asking for just one more year keeps it, as a reach role)
3. off target - relevance below 40 and not shortlisted
4. old + weak - found over 45 days ago, still unverified, posting date unknown or over 45 days,
                relevance below 50

Each archived role records its batch, reason and previous status, so a batch can be undone.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

MIN_RELEVANCE = 40
OLD_DAYS = 45
OLD_MAX_RELEVANCE = 50
WORK_STAGES = ("people", "research", "outreach", "apply")
_YEARS_OVER = re.compile(r"Minimum (\d+) years exceeds the configured (\d+)")


def _days(value: str | None, now: datetime) -> int | None:
    if not value:
        return None
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (now - (when if when.tzinfo else when.replace(tzinfo=timezone.utc))).days


def work_started(row: dict[str, Any]) -> bool:
    """Contacts, drafts, messages, an application draft or a prepared package (a jobs-list row)."""
    stages = row.get("pipeline") or {}
    return bool(
        row.get("contact_count")
        or row.get("draft_count")
        or row.get("outreach_sent")
        or row.get("sent_email_count")
        or row.get("application_draft")
        or any(stages.get(k) in ("done", "running", "failed") for k in WORK_STAGES)
    )


def archive_reason(row: dict[str, Any], now: datetime) -> str | None:
    """Why a Discovered role should be archived, or None to keep it.

    Reach roles are checked later, in plan_archive.
    """
    if row.get("status") != "discovered" or work_started(row):
        return None
    status = row.get("shortlist_status")
    relevance = row.get("scout_score") or 0
    detail = f": {row['fit_reject_reason']}" if row.get("fit_reject_reason") else ""
    if status == "ineligible":
        return "ruled out" + detail
    if status == "stretch":
        return "too senior" + detail
    if status == "shortlist":
        return None
    if relevance < MIN_RELEVANCE:
        return f"off target: relevance {relevance}"
    found, posted = _days(row.get("created_at"), now), _days(row.get("posted_at"), now)
    if (
        status == "needs_evidence"
        and found is not None
        and found > OLD_DAYS
        and (posted is None or posted > OLD_DAYS)
        and relevance < OLD_MAX_RELEVANCE
    ):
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
        evidence = assess_shortlist(
            title=job.title,
            description=job.description,
            locations=job.locations,
            raw=job.raw_payload or {},
        ).evidence
    stretch = [e["reason"] for e in evidence if e["status"] == "stretch"]
    gaps = [
        int(m.group(1)) - int(m.group(2)) for reason in stretch if (m := _YEARS_OVER.search(reason))
    ]
    return bool(stretch) and len(gaps) == len(stretch) and max(gaps) <= 1


def list_rows() -> list[dict[str, Any]]:
    """The rows the Jobs page shows (archived and hidden roles excluded)."""
    from openrole.api.routes.jobs import list_jobs  # lazy: the API imports this package

    listed = list_jobs(limit=100_000)
    return listed if isinstance(listed, list) else listed.get("jobs") or []


def plan_archive(
    *, now: datetime | None = None, rows: list[dict[str, Any]] | None = None
) -> list[tuple[dict[str, Any], str]]:
    now = now or datetime.now(timezone.utc)
    picked = []
    for row in rows if rows is not None else list_rows():
        why = archive_reason(row, now)
        if not why:
            continue
        # Scout's own hard rule (fit_reject_reason) already found it too senior: no reach exception.
        if (
            why.startswith("too senior")
            and not row.get("fit_reject_reason")
            and is_reach(row["id"])
        ):
            continue
        picked.append((row, why))
    return picked


def archive_roles(
    picked: list[tuple[dict[str, Any], str]], batch: str, now: datetime | None = None
) -> list[tuple[dict[str, Any], str]]:
    """Archive the picked roles still on the Discovered board; returns the ones archived."""
    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import sync_kanban_column_from_job
    from openrole.db.session import session_scope

    now = now or datetime.now(timezone.utc)
    done = []
    with session_scope() as session:
        for row, why in picked:
            job = session.get(Job, row["id"])
            if job is None or job.status != JobStatus.DISCOVERED:
                continue
            payload = dict(job.raw_payload or {})
            payload["archived"] = {
                "batch": batch,
                "at": now.isoformat(),
                "reason": why,
                "from_status": job.status.value,
            }
            job.raw_payload = payload
            job.status = JobStatus.ARCHIVED
            sync_kanban_column_from_job(session, job)
            done.append((row, why))
    return done


def undo_batch(batch: str) -> int:
    from sqlalchemy import select

    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import sync_kanban_column_from_job
    from openrole.db.session import session_scope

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


def auto_clean(*, now: datetime | None = None) -> dict[str, Any]:
    """After a Scout run: archive the Discovered roles that don't fit, as one undoable batch."""
    now = now or datetime.now(timezone.utc)
    picked = plan_archive(now=now)
    batch = "auto-" + now.strftime("%Y%m%d-%H%M%S")
    archived = archive_roles(picked, batch, now) if picked else []
    return {
        "archived": len(archived),
        "batch": batch if archived else None,
        "by_reason": dict(Counter(why.split(":")[0] for _, why in archived)),
    }

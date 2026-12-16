"""Who gets outreach drafts for a role, and how many at a time.

Measured on his sends (Dec 2026): a recruiter for the role answered 1 of 4, an executive 1 of 21,
team engineers 0 of 66. So a role gets drafts for its few warmest reachable people only
(``OUTREACH_PEOPLE_PER_ROLE``, default 3). The next people are drafted once he sends or deletes
those drafts. The Send queue's Today list caps first messages a day (``OUTREACH_DAILY_TARGET``).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

# Drafts with these kinds are follow-ups to someone already contacted, not first messages.
FOLLOWUP_KINDS = frozenset({"nudge", "followup", "reply"})


def warmth(meta: dict[str, Any] | None, title: str | None) -> tuple[int, str]:
    """(rank, label): lower rank = more likely to answer. CMU alumni share his school."""
    from openrole.agents.warm_contacts import recruiter_kind

    meta = meta or {}
    tier = str(meta.get("tier") or "")
    alum = bool(meta.get("is_cmu_alumni"))
    kind = meta.get("recruiter_kind") or recruiter_kind(title)
    if kind or tier in ("ROLE_RECRUITER", "GENERAL_RECRUITER"):
        label = {"early_career": "University recruiter", "technical": "Technical recruiter"}.get(
            kind or "", "Recruiter"
        )
        rank = 0 if kind in ("early_career", "technical") or tier == "ROLE_RECRUITER" else 1
        return rank, label + (" · CMU alum" if alum else "")
    if alum:
        return 0, "CMU alum"
    return {
        "HIRING_MANAGER": (2, "Hiring manager"),
        "EXECUTIVE": (3, "Executive"),
        "TEAM_ENGINEER": (4, "Engineer"),
    }.get(tier, (5, ""))


def reachable(contact: Any) -> bool:
    """A working email or a LinkedIn URL, and LinkedIn doesn't show them elsewhere."""
    from openrole.agents.employment_verify import EXCLUDED_EMPLOYMENT

    meta = contact.metadata_json or {}
    if meta.get("employment_status") in EXCLUDED_EMPLOYMENT:
        return False
    email_ok = (
        bool((contact.email or "").strip())
        and meta.get("email_actionable", True) is not False
        and not meta.get("email_bounced")
    )
    return email_ok or bool(contact.linkedin_url)


def _rank_key(contact: Any) -> tuple:
    meta = contact.metadata_json or {}
    verified_email = bool(contact.email) and not meta.get("email_ai_generated")
    priority = contact.priority_rank if contact.priority_rank is not None else 999
    return warmth(meta, contact.title)[0], not verified_email, priority, contact.full_name or ""


def pending_people(session: Any, job_id: str) -> set[str]:
    """People with an unsent first message who have not been contacted yet.

    A sent email frees the slot even when the LinkedIn note is still a draft.
    """
    from openrole.db.models import Outreach, OutreachStatus

    rows = session.execute(
        select(Outreach.contact_id, Outreach.status, Outreach.validation_notes).where(
            Outreach.job_id == job_id,
        )
    ).all()
    contacted: set[str] = set()
    pending: set[str] = set()
    for cid, status, notes in rows:
        if not cid or (notes or {}).get("kind") in FOLLOWUP_KINDS:
            continue
        if status in (OutreachStatus.SENT, OutreachStatus.REPLIED):
            contacted.add(cid)
        elif status in (OutreachStatus.DRAFT, OutreachStatus.REVIEWED):
            pending.add(cid)
    return pending - contacted


def choose_people(
    session: Any,
    job_id: str,
    candidates: list[Any],
    *,
    limit: int | None = None,
    redraft_pending: bool = True,
) -> tuple[list[Any], dict[str, int]]:
    """The people to research and draft for this role now, warmest first.

    People who already have a draft for it count toward the cap (and are re-drafted first unless
    ``redraft_pending`` is off); new people fill only the free places. ``limit`` caps this run.
    """
    from openrole.config import get_settings

    per_role = max(1, int(get_settings().outreach_people_per_role))
    pending_ids = pending_people(session, job_id)
    pending = sorted((c for c in candidates if c.id in pending_ids), key=_rank_key)
    others = sorted(
        (c for c in candidates if c.id not in pending_ids and reachable(c)), key=_rank_key
    )
    new = others[: max(0, per_role - len(pending_ids))]
    chosen = (pending if redraft_pending else []) + new
    if limit is not None:
        chosen = chosen[:limit]
    return chosen, {
        "per_role": per_role,
        "pending": len(pending_ids),
        "new": len(new),
        "waiting": len(others) - len(new),
    }


def room_for(job_id: str, contact_ids: list[str]) -> list[str]:
    """Of these new people (e.g. recruiters a warm search just found), the ones a draft fits."""
    from openrole.db.models import Contact
    from openrole.db.session import session_scope

    if not contact_ids:
        return []
    with session_scope() as session:
        contacts = list(session.scalars(select(Contact).where(Contact.id.in_(contact_ids))))
        chosen, _ = choose_people(session, job_id, contacts, redraft_pending=False)
        return [c.id for c in chosen]


def sent_today(session: Any, now: datetime | None = None) -> int:
    """First messages marked sent today (local day)."""
    from openrole.db.models import Outreach, OutreachStatus

    today = (now or datetime.now(timezone.utc)).astimezone().date()
    rows = session.scalars(
        select(Outreach.validation_notes).where(
            Outreach.status.in_(
                [OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE]
            )
        )
    )
    count = 0
    for notes in rows:
        notes = notes or {}
        if notes.get("kind") in FOLLOWUP_KINDS:
            continue
        try:
            sent = datetime.fromisoformat(str(notes.get("sent_at") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        sent = sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)
        count += sent.astimezone().date() == today
    return count


CLOSED = ("rejected", "archived")


def _archive_path() -> Path:
    from openrole.config import _REPO_ROOT

    return _REPO_ROOT / "data" / "retired-drafts.jsonl"


def retire_closed_role_drafts(*, dry_run: bool = False) -> int:
    """Remove unsent drafts on rejected and archived roles. They can't be sent usefully anymore.

    Each draft is first appended to data/retired-drafts.jsonl (one JSON object per line, with
    its role and person), so nothing is lost. Sent messages are never touched.
    """
    from openrole.db.models import Job, JobStatus, Outreach, OutreachStatus
    from openrole.db.session import session_scope

    closed = [JobStatus(status) for status in CLOSED]
    with session_scope() as session:
        rows = session.execute(
            select(Outreach, Job.status)
            .join(Job, Job.id == Outreach.job_id)
            .where(
                Outreach.status.in_([OutreachStatus.DRAFT, OutreachStatus.REVIEWED]),
                Job.status.in_(closed),
            )
        ).all()
        if dry_run or not rows:
            return len(rows)
        path = _archive_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()
        with path.open("a", encoding="utf-8") as handle:
            for outreach, job_status in rows:
                record = {
                    "retired_at": now,
                    "reason": f"role {job_status.value}",
                    "id": outreach.id,
                    "job_id": outreach.job_id,
                    "contact_id": outreach.contact_id,
                    "channel": outreach.channel.value,
                    "status": outreach.status.value,
                    "subject": outreach.subject,
                    "body": outreach.body,
                    "validation_notes": outreach.validation_notes,
                    "created_at": outreach.created_at.isoformat() if outreach.created_at else None,
                }
                handle.write(json.dumps(record, default=str) + "\n")
        for outreach, _ in rows:
            session.delete(outreach)
    return len(rows)

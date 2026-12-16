"""Notifications: the few events the user should hear about.

Pipeline finished or failed, a role became Ready to apply, Scout / Gmail / the
daily routine finished, a submission needs checking. Step-by-step progress
stays in the activity feed; this is the short list behind the bell.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update

log = logging.getLogger(__name__)

_LEVELS = {"ok", "info", "warn", "err"}
_APPLY_VIEW_KINDS = {"ready_to_apply", "submit_unconfirmed", "submitted"}


def notify(kind: str, title: str, body: str | None = None, *, level: str = "info",
           job_id: str | None = None, link: str | None = None) -> int | None:
    """Record a notification. Never raises: a failed notice must not fail the work."""
    from openrole.db.models import Notification
    from openrole.db.session import init_db, session_scope

    if level not in _LEVELS:
        level = "info"
    if link is None and job_id:
        link = f"/jobs?job={job_id}"
        if kind in _APPLY_VIEW_KINDS:
            link += "&view=application"
    row = Notification(kind=kind[:40], level=level, title=title[:200], body=(body or None) and body[:2000],
                       job_id=job_id, link=link)
    for attempt in range(2):
        try:
            with session_scope() as session:
                session.add(row)
                session.flush()
                return row.id
        except Exception as exc:  # noqa: BLE001
            if attempt == 0 and "no such table" in str(exc):
                init_db()
                row = Notification(kind=row.kind, level=row.level, title=row.title, body=row.body,
                                   job_id=row.job_id, link=row.link)
                continue
            log.warning("notification not saved (%s): %s", kind, exc)
            return None
    return None


def _to_dict(n: Any) -> dict[str, Any]:
    created = n.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return {
        "id": n.id, "kind": n.kind, "level": n.level, "title": n.title, "body": n.body,
        "job_id": n.job_id, "link": n.link,
        "created_at": created.isoformat() if created else None,
        "read": n.read_at is not None,
    }


def list_notifications(limit: int = 30) -> dict[str, Any]:
    from openrole.db.models import Notification
    from openrole.db.session import session_scope

    with session_scope() as session:
        rows = session.scalars(select(Notification).order_by(Notification.id.desc()).limit(limit)).all()
        unread = session.scalar(select(func.count()).select_from(Notification).where(Notification.read_at.is_(None)))
        return {"items": [_to_dict(r) for r in rows], "unread": int(unread or 0)}


def mark_read(upto_id: int | None = None) -> int:
    from openrole.db.models import Notification
    from openrole.db.session import session_scope

    stmt = update(Notification).where(Notification.read_at.is_(None))
    if upto_id is not None:
        stmt = stmt.where(Notification.id <= upto_id)
    with session_scope() as session:
        result = session.execute(stmt.values(read_at=datetime.now(timezone.utc)))
        return int(result.rowcount or 0)
